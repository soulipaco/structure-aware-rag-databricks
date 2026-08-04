"""Stage 3b — deterministic quality validation.

Runs after extraction, before anything expensive. The checks are intentionally
boring: they catch the failure modes that produce output which *looks* fine and
poisons retrieval quietly.

The distinction between ``issues`` and ``warnings`` is the useful part. An issue
means the extraction probably did not work and the document should not be
trusted in the index. A warning means it worked but a human should look. Only
issues can fail a document, so a noisy warning does not block a run.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from .contracts import ExtractionResult, QualityReport

LOGGER = logging.getLogger(__name__)

#: Below this, an "extraction" is almost certainly an empty or unreadable file.
MIN_CHARS = 100

#: Confidence bands reported by extractors.
MIN_CONFIDENCE = 0.5
WARN_CONFIDENCE = 0.7

#: A document where most sections are empty parsed structurally but not
#: substantively — usually a layout the extractor misread.
MAX_EMPTY_SECTION_RATIO = 0.5


def validate(result: ExtractionResult) -> QualityReport:
    """Check one extraction result and return its report."""
    issues: list[str] = []
    warnings: list[str] = list(result.warnings)

    section_count = len(result.sections)
    table_count = len(result.tables)
    char_count = result.char_count

    if char_count < MIN_CHARS:
        issues.append(f"very short extraction ({char_count} chars) — likely empty or unreadable")

    if section_count == 0 and table_count == 0:
        issues.append("no sections and no tables — structure was not recovered")

    if result.confidence < MIN_CONFIDENCE:
        issues.append(f"low extractor confidence ({result.confidence:.2f})")
    elif result.confidence < WARN_CONFIDENCE:
        warnings.append(f"moderate extractor confidence ({result.confidence:.2f})")

    empty_sections = [s for s in result.sections if not s.content.strip()]
    if empty_sections:
        ratio = len(empty_sections) / section_count
        message = f"{len(empty_sections)} of {section_count} section(s) have no content"
        if ratio > MAX_EMPTY_SECTION_RATIO:
            issues.append(message)
        else:
            warnings.append(message)

    headerless = [t for t in result.tables if not t.headers]
    if headerless:
        warnings.append(f"{len(headerless)} table(s) have no header row")

    ragged = [
        t for t in result.tables
        if t.headers and any(len(r) != len(t.headers) for r in t.rows)
    ]
    if ragged:
        warnings.append(f"{len(ragged)} table(s) have rows that do not match the header width")

    if result.ocr_used:
        warnings.append("OCR was used — values should be spot-checked before they are relied on")

    # A single giant section means chunking will have no structure to work
    # with, so retrieval will return whole documents instead of answers.
    if section_count == 1 and char_count > 20_000:
        warnings.append(
            "one section over 20k chars — no heading structure to chunk on, "
            "retrieval will be coarse"
        )

    score = _score(char_count, section_count, table_count, result.confidence, issues)
    status = "passed" if not issues else ("warning" if score >= 0.5 else "failed")

    report = QualityReport(
        source_id=result.source_id,
        file_name=result.file_name,
        status=status,
        score=round(score, 3),
        char_count=char_count,
        section_count=section_count,
        table_count=table_count,
        confidence=result.confidence,
        ocr_used=result.ocr_used,
        issues=issues,
        warnings=warnings,
    )

    LOGGER.info(
        "Quality %s: status=%s score=%.2f issues=%d warnings=%d",
        result.file_name, status, score, len(issues), len(warnings),
    )
    return report


def _score(
    char_count: int, section_count: int, table_count: int, confidence: float, issues: Sequence[str]
) -> float:
    """Blend extractor confidence with observed structural richness."""
    score = confidence
    if char_count >= 500:
        score += 0.1
    if section_count > 1:
        score += 0.1
    if table_count:
        score += 0.05
    score -= 0.1 * len(issues)
    return max(0.0, min(1.0, score))


def coverage(reports: Sequence[QualityReport]) -> str:
    """Corpus-level summary, for the end of a run."""
    if not reports:
        return "No documents validated."

    counts = {"passed": 0, "warning": 0, "failed": 0}
    for report in reports:
        counts[report.status] = counts.get(report.status, 0) + 1

    mean = sum(r.score for r in reports) / len(reports)
    lines = [
        f"Validated {len(reports)} document(s), mean score {mean:.3f}",
        f"  passed  {counts['passed']:>5}",
        f"  warning {counts['warning']:>5}",
        f"  failed  {counts['failed']:>5}",
    ]

    failed = [r for r in reports if r.status == "failed"]
    if failed:
        lines.append("")
        lines.append("Failed documents:")
        for report in failed[:20]:
            lines.append(f"  {report.file_name}: {'; '.join(report.issues[:2])}")
        if len(failed) > 20:
            lines.append(f"  ... and {len(failed) - 20} more")
    return "\n".join(lines)
