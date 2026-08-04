"""Stage 4 — knowledge-base authoring.

Turns extraction artifacts into knowledge-base documents. This is the boundary
between the two halves of the system: everything before it is about reading
source files, everything after it consumes authored documents and knows nothing
about the original formats.

**The one design decision that matters here.** Provenance goes in a structured
front-matter block, never in the document body.

That sounds like formatting trivia. It is not — it decides retrieval quality.
Body prose becomes retrievable chunks, so an authoring format that writes
metadata as body sections ("## Source", "## Extraction Notes") puts a
near-identical block into every document in the corpus. Those blocks then
compete with real content for every query: they are short, they are
topically generic, and there are as many of them as there are documents. A
query about a policy retrieves forty "Source" sections.

Keeping provenance in front matter means the body is only ever answerable
content, while the metadata stays queryable as filters. Corpora migrated from a
prose-metadata format still carry those headings, so the chunker recognises and
excludes them — see :data:`structured_kb.config.META_SECTION_HEADINGS`.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from pathlib import Path

from .contracts import (
    DocumentProvenance,
    ExtractionResult,
    KbDocument,
    QualityReport,
    ReferenceSet,
    Section,
    stable_id,
)

LOGGER = logging.getLogger(__name__)

#: Cap on the number of unresolved references carried forward. They are a
#: diagnostic aid, not data, and a document with 300 candidates would otherwise
#: bloat every row that references it.
MAX_UNRESOLVED_CARRIED = 10

#: Same reasoning for warnings.
MAX_WARNINGS_CARRIED = 5

#: Sections shorter than this are merged into the next one. A heading with a
#: single line under it produces a chunk too small to answer anything.
MIN_SECTION_CHARS = 80


def author(
    result: ExtractionResult,
    *,
    quality: QualityReport | None = None,
    references: ReferenceSet | None = None,
    project_id: str = "",
    collection_id: str = "",
    split_by_section: bool = True,
    max_chars: int = 6000,
) -> list[KbDocument]:
    """Build knowledge-base documents from one extraction result.

    Args:
        result: Extractor output.
        quality: Report from :mod:`structured_kb.quality`, if it was run.
        references: Candidates from :mod:`structured_kb.relations`, if detected.
        project_id: Logical scope, carried into every chunk.
        collection_id: Logical scope, carried into every chunk.
        split_by_section: One document per section (better retrieval
            granularity) versus one per source file.
        max_chars: Split threshold when grouping sections.

    Returns:
        One or more :class:`KbDocument`. Empty when there is nothing to author.
    """
    document_id = stable_id(result.source_id)
    groups = (
        _group_sections(result.sections, max_chars)
        if split_by_section and result.sections
        else [(None, result.text)]
    )

    documents: list[KbDocument] = []
    for index, (section, body) in enumerate(groups):
        if not body.strip():
            continue

        title = (section.title if section else "") or _title_from(result)
        provenance = _provenance(
            result,
            section=section,
            quality=quality,
            references=references,
            document_id=document_id,
            index=index,
        )
        documents.append(
            KbDocument(
                title=title,
                body=body.strip(),
                provenance=provenance,
                relative_path=_output_path(result, title, index, len(groups)),
            )
        )

    if not documents:
        LOGGER.warning("Nothing to author for %s — no non-empty content", result.file_name)

    return documents


def _provenance(
    result: ExtractionResult,
    *,
    section: Section | None,
    quality: QualityReport | None,
    references: ReferenceSet | None,
    document_id: str,
    index: int,
) -> DocumentProvenance:
    """Assemble the evidence-conditioned provenance block.

    Every field here is either always-observable (the source path) or genuinely
    conditional (a warning list that is empty when checks passed). Nothing is
    invented to make the record look complete.
    """
    warnings = list(quality.warnings if quality else result.warnings)
    if quality:
        warnings = quality.warnings + quality.issues

    return DocumentProvenance(
        # scope — empty string when the source does not identify one
        category=result.category,
        account_id=str(result.metadata.get("account_id", "") or ""),
        form_id=str(result.metadata.get("form_id", "") or ""),
        # source — the citation anchor, always present
        source_file=result.relative_path,
        source_location=(section.source_location if section else f"file:{result.file_name}"),
        document_id=document_id,
        section_id=(section.section_id if section else stable_id(result.source_id, str(index))),
        # references — empty lists when the detector found nothing
        references=list(references.resolved) if references else [],
        unresolved_references=(
            list(references.unresolved[:MAX_UNRESOLVED_CARRIED]) if references else []
        ),
        # extraction notes
        extraction_method=f"{result.extractor}@{result.extractor_version}",
        ocr_used=result.ocr_used,
        confidence=round(quality.score if quality else result.confidence, 3),
        warnings=warnings[:MAX_WARNINGS_CARRIED],
    )


def _group_sections(
    sections: Sequence[Section], max_chars: int
) -> list[tuple[Section | None, str]]:
    """Group sections into documents under ``max_chars``.

    Short sections are merged forward so a heading with one line beneath it does
    not become a document of its own. Oversized sections are left intact: the
    chunker splits them later with paragraph overlap, which is a better place to
    do it because it can preserve the heading breadcrumb on every piece.
    """
    groups: list[tuple[Section | None, str]] = []
    pending: list[Section] = []
    pending_chars = 0

    def flush() -> None:
        nonlocal pending, pending_chars
        if not pending:
            return
        head = pending[0]
        body = "\n\n".join(_render(s) for s in pending)
        groups.append((head, body))
        pending = []
        pending_chars = 0

    for section in sections:
        content = section.content.strip()
        if not content:
            continue

        if pending_chars and pending_chars + len(content) > max_chars:
            flush()

        pending.append(section)
        pending_chars += len(content)

        if pending_chars >= MIN_SECTION_CHARS and pending_chars >= max_chars:
            flush()

    flush()
    return groups


def _render(section: Section) -> str:
    """Render a section with a heading, so the chunker can see the structure.

    The heading level is preserved from the source document; that is what makes
    the reconstructed breadcrumb match the original hierarchy.
    """
    if not section.title:
        return section.content.strip()

    path = [part.strip() for part in section.heading_path.split(" > ") if part.strip()]
    if len(path) > 1 and path[-1] == section.title:
        final_level = max(2, min(6, section.level + 1))
        first_level = max(2, final_level - len(path) + 1)
        headings = [
            f"{'#' * min(6, first_level + offset)} {part}"
            for offset, part in enumerate(path)
        ]
        return "\n\n".join([*headings, section.content.strip()])

    hashes = "#" * max(2, min(6, section.level + 1))
    return f"{hashes} {section.title}\n\n{section.content.strip()}"


def _title_from(result: ExtractionResult) -> str:
    stem = Path(result.file_name).stem
    return re.sub(r"[_\-]+", " ", stem).strip().title() or result.file_name


def _output_path(result: ExtractionResult, title: str, index: int, total: int) -> str:
    """Category-partitioned output path with a stable, filesystem-safe name."""
    slug = _slug(title) or f"section_{index + 1}"
    if total > 1:
        slug = f"{_slug(Path(result.file_name).stem)}__{slug}"
    return f"{result.category or 'uncategorised'}/{slug}.md"


def _slug(value: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", value.lower())
    slug = re.sub(r"[\s_-]+", "_", slug).strip("_")
    return slug[:80]


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def render(document: KbDocument) -> str:
    """Serialise to markdown: front-matter provenance block, then body."""
    p = document.provenance
    lines = [
        "---",
        f"title: {json.dumps(document.title, ensure_ascii=False)}",
        f"category: {json.dumps(p.category, ensure_ascii=False)}",
        f"account_id: {json.dumps(p.account_id, ensure_ascii=False)}",
        f"form_id: {json.dumps(p.form_id, ensure_ascii=False)}",
        f"source_file: {json.dumps(p.source_file, ensure_ascii=False)}",
        f"source_location: {json.dumps(p.source_location, ensure_ascii=False)}",
        f"document_id: {json.dumps(p.document_id, ensure_ascii=False)}",
        f"section_id: {json.dumps(p.section_id, ensure_ascii=False)}",
        f"references: {json.dumps(p.references, ensure_ascii=False)}",
        f"unresolved_references: {json.dumps(p.unresolved_references, ensure_ascii=False)}",
        f"extraction_method: {json.dumps(p.extraction_method, ensure_ascii=False)}",
        f"ocr_used: {'true' if p.ocr_used else 'false'}",
        f"confidence: {p.confidence:.3f}",
        f"warnings: {json.dumps(p.warnings, ensure_ascii=False)}",
        "---",
        "",
        f"# {document.title}",
        "",
        document.body.strip(),
        "",
    ]
    return "\n".join(lines)


def parse_front_matter(text: str) -> tuple[dict[str, object], str]:
    """Split a rendered document into ``(front_matter, body)``.

    Values are JSON-decoded where possible so lists and booleans survive the
    round trip; anything that is not valid JSON is kept as a raw string rather
    than dropped.
    """
    if not text.startswith("---"):
        return {}, text

    end = text.find("\n---", 3)
    if end == -1:
        return {}, text

    front_matter: dict[str, object] = {}
    for line in text[3:end].strip().splitlines():
        if ":" not in line:
            continue
        key, _, raw = line.partition(":")
        raw = raw.strip()
        try:
            front_matter[key.strip()] = json.loads(raw)
        except (ValueError, TypeError):
            front_matter[key.strip()] = raw

    return front_matter, text[end + 4:].lstrip("\n")


def write(documents: Sequence[KbDocument], kb_root: str | Path, *, dry_run: bool = False) -> list[str]:
    """Write documents under ``kb_root``; returns the paths written or planned."""
    root = Path(kb_root)
    written: list[str] = []

    for document in documents:
        target = root / document.relative_path
        written.append(target.as_posix())
        if dry_run:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render(document), encoding="utf-8")

    LOGGER.info(
        "%s %d knowledge-base document(s) under %s",
        "Planned" if dry_run else "Wrote", len(written), root,
    )
    return written
