"""Stage 2 — planning.

Turns a manifest into an explicit decision per file: extract it with this
extractor and these capabilities, or skip it for this stated reason.

Two ideas carry most of the value here.

**Files are not interchangeable.** A spreadsheet of scoring criteria, a slide
deck with speaker notes, and a scanned PDF need different handling, and getting
it wrong is silent: you still get text out, it is just missing the table
structure or the notes that carried the meaning. Resolving capability
requirements from ``(category, file_type)`` up front makes the decision
reviewable before any compute is spent.

**Skips are decisions, not omissions.** Every skipped file gets a
``skip_reason``. A plan where 900 of 1,000 files are skipped because their
content hash is unchanged is a healthy incremental run; a plan where they are
skipped because the extractor is missing is an incident. Those two look
identical unless the reason is recorded.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path

from .contracts import DiscoveredFile, ExtractionCapabilities, PlanEntry

LOGGER = logging.getLogger(__name__)

#: Processing modes. ``full`` is the incremental default: everything whose
#: content or extractor version changed.
MODES = (
    "full",
    "selected_files",
    "selected_folders",
    "reprocess_failed",
    "reprocess_stale",
    "discovery_only",
)

_FILE_TYPE_TO_EXTRACTOR: Mapping[str, str] = {
    "markdown": "markdown",
    "text": "markdown",
    "delimited": "delimited",
    "json": "json",
    "xml": "ecfr_xml",
    # Declared so planning is honest about what a corpus contains, but no
    # extractor is registered for these yet — see registry.available().
    "spreadsheet": "spreadsheet",
    "word": "word",
    "pdf": "pdf",
    "slides": "slides",
}

#: Categories whose meaning lives mostly in tables rather than prose.
_TABLE_HEAVY = frozenset({"specification", "account_profile", "reference", "glossary"})

#: Categories where scanned or image-embedded content is common enough that OCR
#: should be requested when the file type could carry it.
_OCR_CANDIDATES = frozenset({"guide", "onboarding", "account_profile"})

#: Priority order, so a partial run does the load-bearing documents first.
_PRIORITY = {
    "policy": 1,
    "legal": 2,
    "procedure": 3,
    "specification": 4,
    "onboarding": 5,
    "account_profile": 6,
    "guide": 7,
    "reference": 8,
    "glossary": 9,
    "uncategorised": 50,
}


def capabilities_for(category: str, file_type: str) -> ExtractionCapabilities:
    """Resolve what an extractor must do for this ``(category, file_type)``."""
    return ExtractionCapabilities(
        tables=category in _TABLE_HEAVY or file_type in {"spreadsheet", "delimited", "word"},
        sheet_iteration=file_type == "spreadsheet",
        slide_iteration=file_type == "slides",
        speaker_notes=file_type == "slides",
        image_detection=file_type in {"slides", "word", "pdf"},
        ocr=category in _OCR_CANDIDATES and file_type in {"pdf", "slides"},
    )


def plan(
    entries: Sequence[DiscoveredFile],
    *,
    state: Mapping[str, Mapping[str, object]] | None = None,
    mode: str = "full",
    force: bool = False,
    selected_files: Sequence[str] | None = None,
    selected_folders: Sequence[str] | None = None,
    extractor_versions: Mapping[str, str] | None = None,
) -> list[PlanEntry]:
    """Produce one :class:`PlanEntry` per manifest entry.

    Args:
        entries: Manifest from :func:`structured_kb.discovery.discover`.
        state: ``source_id -> last run record``, used for the incremental skip.
        mode: One of :data:`MODES`.
        force: Ignore the incremental check and plan everything.
        selected_files: Relative paths to include, for ``selected_files`` mode.
        selected_folders: Path prefixes to include, for ``selected_folders``.
        extractor_versions: ``extractor -> version``. A version bump
            invalidates prior output, because the same input now yields
            different output.
    """
    if mode not in MODES:
        raise ValueError(f"Unknown mode {mode!r}; expected one of {', '.join(MODES)}")

    prior = dict(state or {})
    versions = dict(extractor_versions or {})
    out: list[PlanEntry] = []

    for entry in entries:
        skip = _skip_reason(
            entry,
            prior=prior,
            mode=mode,
            force=force,
            selected_files=selected_files,
            selected_folders=selected_folders,
            versions=versions,
        )
        if skip is not None:
            out.append(_entry(entry, "skip", skip_reason=skip))
            continue

        extractor = _FILE_TYPE_TO_EXTRACTOR[entry.file_type]
        out.append(
            _entry(
                entry,
                "extract",
                extractor=extractor,
                extractor_version=versions.get(extractor, "1.0"),
                capabilities=capabilities_for(entry.category, entry.file_type),
            )
        )

    to_extract = sum(1 for p in out if p.action == "extract")
    LOGGER.info("Plan: %d to extract, %d skipped", to_extract, len(out) - to_extract)
    return out


def _skip_reason(
    entry: DiscoveredFile,
    *,
    prior: Mapping[str, Mapping[str, object]],
    mode: str,
    force: bool,
    selected_files: Sequence[str] | None,
    selected_folders: Sequence[str] | None,
    versions: Mapping[str, str],
) -> str | None:
    """Return why this file should be skipped, or None to extract it."""
    if not entry.enabled:
        return entry.skip_reason or "disabled in manifest"

    if entry.file_type not in _FILE_TYPE_TO_EXTRACTOR:
        return f"unsupported file type: {entry.file_type}"

    if mode == "discovery_only":
        return "discovery_only mode"

    if mode == "selected_files" and (
        not selected_files or entry.relative_path not in set(selected_files)
    ):
        return "not in selected_files"

    if mode == "selected_folders":
        prefixes = tuple(selected_folders or ())
        if not prefixes or not entry.relative_path.startswith(prefixes):
            return "not in selected_folders"

    record = prior.get(entry.source_id, {})
    status = record.get("status")

    if mode == "reprocess_failed" and status != "failed":
        return "not a failed extraction"

    if force or mode == "reprocess_failed":
        return None

    if mode in ("full", "reprocess_stale"):
        extractor = _FILE_TYPE_TO_EXTRACTOR[entry.file_type]
        current_version = versions.get(extractor, "1.0")
        unchanged = (
            status == "completed"
            and record.get("content_hash") == entry.content_hash
            and record.get("extractor_version") == current_version
        )
        if unchanged:
            return "unchanged: content hash and extractor version both match"

    return None


def _entry(
    source: DiscoveredFile,
    action: str,
    *,
    skip_reason: str | None = None,
    extractor: str | None = None,
    extractor_version: str | None = None,
    capabilities: ExtractionCapabilities | None = None,
) -> PlanEntry:
    return PlanEntry(
        source_id=source.source_id,
        relative_path=source.relative_path,
        file_name=source.file_name,
        file_type=source.file_type,
        category=source.category,
        action=action,
        skip_reason=skip_reason,
        extractor=extractor,
        extractor_version=extractor_version,
        capabilities=capabilities or ExtractionCapabilities(),
        priority=_PRIORITY.get(source.category, 99),
    )


def ordered(plan_entries: Sequence[PlanEntry]) -> list[PlanEntry]:
    """Extractable entries, highest priority first."""
    return sorted(
        (p for p in plan_entries if p.action == "extract"),
        key=lambda p: (p.priority, p.relative_path),
    )


def explain(plan_entries: Sequence[PlanEntry]) -> str:
    """Summarise a plan, grouping skips by reason.

    The grouped reasons are the point: they turn "873 skipped" into something a
    reviewer can sanity-check at a glance.
    """
    extract = [p for p in plan_entries if p.action == "extract"]
    reasons: dict[str, int] = {}
    for p in plan_entries:
        if p.action == "skip":
            reasons[p.skip_reason or "unspecified"] = reasons.get(p.skip_reason or "unspecified", 0) + 1

    lines = [f"Planned: {len(extract)} extract, {sum(reasons.values())} skip"]
    if extract:
        lines.append("")
        lines.append("Extractors:")
        by_extractor: dict[str, int] = {}
        for p in extract:
            by_extractor[p.extractor or "?"] = by_extractor.get(p.extractor or "?", 0) + 1
        for name, count in sorted(by_extractor.items()):
            lines.append(f"  {name:<24} {count:>5}")
    if reasons:
        lines.append("")
        lines.append("Skip reasons:")
        for reason, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {count:>5}  {reason}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Run state — what makes the pipeline incremental
# ---------------------------------------------------------------------------


def load_state(path: str | Path) -> dict[str, dict[str, object]]:
    """Load ``source_id -> last run record``; empty on first run."""
    target = Path(path)
    if not target.exists():
        return {}
    records = json.loads(target.read_text(encoding="utf-8"))
    return {r["source_id"]: r for r in records if "source_id" in r}


def save_state(state: Mapping[str, Mapping[str, object]], path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(list(state.values()), indent=2, ensure_ascii=False), encoding="utf-8"
    )
