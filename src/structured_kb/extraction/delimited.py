"""Delimited-file extractor for ``.csv`` / ``.tsv`` sources.

Included because tabular sources are where naive text extraction fails most
visibly. Flattening a spreadsheet to whitespace-separated text destroys the
row-column relationship that carried the meaning: a criterion, its weight, and
whether it is a hard fail become three unrelated words.

This extractor keeps the grid. Each table becomes both structured rows and a
markdown rendering, and — when a natural grouping column is present — one
section per group, so retrieval can hit a single criterion rather than the whole
sheet.
"""

from __future__ import annotations

import csv
import io

from ..contracts import ExtractionResult, PlanEntry
from .base import BaseExtractor, register, to_markdown_table

#: Below this many rows, per-group sections cost more than they help.
_MIN_ROWS_TO_GROUP = 4

#: A column is treated as a grouping key when it repeats enough to form real
#: groups but is not so unique that every row becomes its own section.
_MAX_GROUP_RATIO = 0.6

_CANDIDATE_GROUP_NAMES = (
    "section", "category", "group", "topic", "area", "dimension", "type",
)


class DelimitedExtractor(BaseExtractor):
    """Structure-preserving extractor for delimited text."""

    name = "delimited"
    version = "1.1"
    supports = frozenset({"tables"})

    def extract(self, path: str, entry: PlanEntry) -> ExtractionResult:
        raw = _read(path)
        result = self._result(path, entry, "")

        if not raw.strip():
            result.warnings.append("file is empty")
            result.confidence = 0.0
            return result

        delimiter = _sniff(raw, entry.relative_path)
        rows = list(csv.reader(io.StringIO(raw), delimiter=delimiter))
        rows = [r for r in rows if any(cell.strip() for cell in r)]

        if not rows:
            result.warnings.append("no non-empty rows")
            result.confidence = 0.0
            return result

        headers = [h.strip() or f"column_{i + 1}" for i, h in enumerate(rows[0])]
        data = rows[1:]

        if not data:
            result.warnings.append("header row only — no data rows")
            result.confidence = 0.3

        result.tables.append(
            self._table(
                entry,
                headers=headers,
                rows=data,
                location=f"file:{entry.file_name}",
                index=0,
                caption=entry.file_name,
            )
        )

        group_column = _pick_group_column(headers, data)
        if group_column is None:
            result.sections.append(
                self._section(
                    entry,
                    title=entry.file_name,
                    content=to_markdown_table(headers, data),
                    location=f"file:{entry.file_name}",
                    level=1,
                    heading_path=entry.file_name,
                    index=0,
                )
            )
        else:
            column_index = headers.index(group_column)
            for index, (group, group_rows) in enumerate(_group_by(data, column_index)):
                result.sections.append(
                    self._section(
                        entry,
                        title=group,
                        content=to_markdown_table(headers, group_rows),
                        location=f"rows:{group_column}={group}",
                        level=1,
                        heading_path=f"{entry.file_name} > {group}",
                        index=index,
                    )
                )
            result.metadata["group_column"] = group_column

        result.text = "\n\n".join(
            f"## {s.title}\n\n{s.content}" for s in result.sections
        )
        result.metadata["row_count"] = len(data)
        result.metadata["column_count"] = len(headers)
        result.metadata["delimiter"] = delimiter
        result.confidence = 0.95 if data else result.confidence
        return result


def _read(path: str) -> str:
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
        return handle.read()


def _sniff(raw: str, relative_path: str) -> str:
    """Pick a delimiter, preferring the extension and falling back to counting."""
    if relative_path.lower().endswith(".tsv"):
        return "\t"
    sample = "\n".join(raw.splitlines()[:5])
    return "\t" if sample.count("\t") > sample.count(",") else ","


def _pick_group_column(headers: list[str], data: list[list[str]]) -> str | None:
    """Choose a column whose repeated values form useful sections.

    Prefers a conventionally-named column; otherwise takes the leftmost column
    whose distinct-value ratio suggests real grouping rather than a key column.
    """
    if len(data) < _MIN_ROWS_TO_GROUP:
        return None

    lowered = [h.strip().lower() for h in headers]
    for candidate in _CANDIDATE_GROUP_NAMES:
        for index, name in enumerate(lowered):
            if candidate in name and _is_groupable(data, index):
                return headers[index]

    for index in range(len(headers)):
        if _is_groupable(data, index):
            return headers[index]
    return None


def _is_groupable(data: list[list[str]], index: int) -> bool:
    values = [row[index].strip() for row in data if index < len(row) and row[index].strip()]
    if len(values) < _MIN_ROWS_TO_GROUP:
        return False
    distinct = len(set(values))
    return 1 < distinct <= max(2, int(len(values) * _MAX_GROUP_RATIO))


def _group_by(data: list[list[str]], index: int) -> list[tuple[str, list[list[str]]]]:
    """Group rows by a column, preserving first-appearance order."""
    order: list[str] = []
    buckets: dict[str, list[list[str]]] = {}
    for row in data:
        key = row[index].strip() if index < len(row) and row[index].strip() else "(unspecified)"
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(row)
    return [(key, buckets[key]) for key in order]


register("delimited", DelimitedExtractor)
