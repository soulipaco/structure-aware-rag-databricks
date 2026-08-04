"""Extractor interface and registry.

Every extractor takes a file path plus the plan entry that describes what is
required of it, and returns one :class:`ExtractionResult`. Because the contract
is identical across file types, everything downstream — quality validation,
reference detection, KB authoring, chunking — is written once.

The registry deliberately distinguishes *planned* from *available*. A corpus
containing PDFs will produce plan entries asking for a ``pdf`` extractor even
though none is registered here; :func:`available` and :func:`missing` make that
gap visible instead of letting it surface as a crash halfway through a run.
"""

from __future__ import annotations

import logging
from typing import Protocol, runtime_checkable

from ..contracts import ExtractionResult, PlanEntry, Section, Table, stable_id

LOGGER = logging.getLogger(__name__)


@runtime_checkable
class Extractor(Protocol):
    """Structural interface every extractor satisfies."""

    name: str
    version: str

    def extract(self, path: str, entry: PlanEntry) -> ExtractionResult:
        """Read ``path`` and return structured artifacts."""
        ...


class BaseExtractor:
    """Shared scaffolding: result construction and capability reporting."""

    name: str = "base"
    version: str = "1.0"

    #: Capabilities this extractor can actually satisfy. Anything the plan asks
    #: for that is not listed here becomes a warning on the result, so an
    #: unmet requirement is recorded next to the output it affected.
    supports: frozenset[str] = frozenset()

    def extract(self, path: str, entry: PlanEntry) -> ExtractionResult:
        raise NotImplementedError

    # -- helpers for subclasses --------------------------------------------

    def _result(self, path: str, entry: PlanEntry, text: str = "") -> ExtractionResult:
        return ExtractionResult(
            source_id=entry.source_id,
            relative_path=entry.relative_path,
            file_name=entry.file_name,
            file_type=entry.file_type,
            category=entry.category,
            extractor=self.name,
            extractor_version=self.version,
            text=text,
            warnings=list(self._unmet(entry)),
        )

    def _unmet(self, entry: PlanEntry) -> list[str]:
        """Requirements the plan asked for that this extractor cannot meet."""
        requested = {
            field for field, value in vars(entry.capabilities).items() if value
        }
        return [
            f"capability not supported by {self.name} extractor: {name}"
            for name in sorted(requested - self.supports)
        ]

    def _section(
        self,
        entry: PlanEntry,
        *,
        title: str,
        content: str,
        location: str,
        level: int,
        heading_path: str,
        index: int,
    ) -> Section:
        return Section(
            section_id=stable_id(entry.source_id, str(index), title),
            title=title,
            content=content,
            source_location=location,
            level=level,
            heading_path=heading_path,
        )

    def _table(
        self,
        entry: PlanEntry,
        *,
        headers: list[str],
        rows: list[list[str]],
        location: str,
        index: int,
        caption: str = "",
    ) -> Table:
        return Table(
            table_id=stable_id(entry.source_id, "table", str(index)),
            location=location,
            headers=headers,
            rows=rows,
            markdown=to_markdown_table(headers, rows),
            caption=caption,
        )


def to_markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    """Render a table as GitHub-flavoured markdown.

    Tables are carried as markdown as well as structured rows because that is
    the form a language model reads most reliably, while the structured rows
    stay available for deterministic checks.
    """
    if not headers:
        return ""
    width = len(headers)
    lines = [
        "| " + " | ".join(_cell(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        padded = list(row[:width]) + [""] * max(0, width - len(row))
        lines.append("| " + " | ".join(_cell(c) for c in padded) + " |")
    return "\n".join(lines)


def _cell(value: object) -> str:
    """Escape pipes so one cell cannot break the table structure."""
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_REGISTRY: dict[str, type[BaseExtractor]] = {}

#: Extractors the planner may request but which are not implemented here.
#: Listed explicitly so the gap is documented rather than discovered at
#: runtime. See docs/roadmap.md.
NOT_IMPLEMENTED: frozenset[str] = frozenset({"spreadsheet", "word", "pdf", "slides"})


def register(name: str, cls: type[BaseExtractor]) -> None:
    _REGISTRY[name] = cls


def get(name: str) -> BaseExtractor | None:
    """Instantiate the extractor called ``name``, or return None."""
    cls = _REGISTRY.get(name)
    return cls() if cls is not None else None


def available() -> frozenset[str]:
    return frozenset(_REGISTRY)


def missing(requested: frozenset[str]) -> frozenset[str]:
    """Requested extractors that are not registered."""
    return requested - available()


def versions() -> dict[str, str]:
    """``extractor -> version``, for the planner's staleness check."""
    return {name: cls.version for name, cls in _REGISTRY.items()}
