"""Markdown and plain-text extractor.

Produces one :class:`Section` per heading, carrying the full breadcrumb from the
document root. That breadcrumb is what later stages use to give an otherwise
context-free chunk its meaning: "Must be at least B2" is unsearchable on its
own and perfectly clear as
``Language Requirements > Written Assessment > Must be at least B2``.

Embedded pipe tables are lifted into structured :class:`Table` records while
being left in place in the section text, so table content is both machine-
readable and preserved in reading order.
"""

from __future__ import annotations

import re

from ..contracts import ExtractionResult, PlanEntry
from .base import BaseExtractor, register

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*$", re.MULTILINE)
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_DIVIDER = re.compile(r"^\s*\|[\s:\-|]+\|\s*$")


class MarkdownExtractor(BaseExtractor):
    """Heading-aware extractor for ``.md`` and ``.txt`` sources."""

    name = "markdown"
    version = "1.1"
    supports = frozenset({"tables"})

    def extract(self, path: str, entry: PlanEntry) -> ExtractionResult:
        text = _read(path)
        result = self._result(path, entry, text)

        if not text.strip():
            result.warnings.append("file is empty")
            result.confidence = 0.0
            return result

        body = _strip_front_matter(text)
        blocks = _split_by_heading(body)

        table_index = 0
        for index, block in enumerate(blocks):
            content = block["content"].strip()
            if not content:
                continue

            result.sections.append(
                self._section(
                    entry,
                    title=block["title"] or entry.file_name,
                    content=content,
                    location=f"heading:{block['raw_heading']}" if block["raw_heading"] else "body:preamble",
                    level=block["level"],
                    heading_path=block["heading_path"],
                    index=index,
                )
            )

            for headers, rows in _find_tables(content):
                result.tables.append(
                    self._table(
                        entry,
                        headers=headers,
                        rows=rows,
                        location=f"heading:{block['heading_path']}",
                        index=table_index,
                        caption=block["title"],
                    )
                )
                table_index += 1

        if not result.sections:
            result.warnings.append("no headings found — document treated as a single section")

        # Confidence reflects how much structure was recovered, not how much
        # text: a wall of prose with no headings chunks far worse than a short
        # well-structured document, and the score should say so.
        result.confidence = 0.95 if len(result.sections) > 1 else 0.6
        result.metadata["heading_count"] = len(result.sections)
        result.metadata["table_count"] = len(result.tables)
        return result


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _strip_front_matter(text: str) -> str:
    """Drop a leading ``---`` block.

    A source document's own front matter belongs to the upstream system, not to
    this pipeline's provenance contract, so it is not carried into sections.
    """
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    return text[end + 4:].lstrip("\n") if end != -1 else text


def _split_by_heading(text: str) -> list[dict]:
    """Split into heading-bounded blocks, each tagged with its breadcrumb.

    The heading stack is truncated to levels above the current one before the
    new heading is pushed, so ``##`` after ``### ###`` correctly pops back out
    to depth one rather than accumulating stale ancestors.
    """
    blocks: list[dict] = []
    stack: list[tuple[int, str]] = []
    matches = list(_HEADING.finditer(text))

    if not matches:
        return [{
            "title": "",
            "raw_heading": "",
            "level": 0,
            "heading_path": "",
            "content": text,
        }]

    # Text before the first heading, if any.
    preamble = text[: matches[0].start()].strip()
    if preamble:
        blocks.append({
            "title": "",
            "raw_heading": "",
            "level": 0,
            "heading_path": "",
            "content": preamble,
        })

    for position, match in enumerate(matches):
        level = len(match.group(1))
        title = match.group(2).strip()
        stack = [(lvl, t) for lvl, t in stack if lvl < level]
        stack.append((level, title))

        # An H1 is the document's title, not a section of it, so it is left out
        # of the breadcrumb. Including it would prefix every path in every
        # document with the same string, which adds no discriminating signal to
        # the embedding and costs tokens on every chunk. The chunker applies the
        # same rule — see structured_kb.chunking._blocks.
        path_parts = [t for lvl, t in stack if lvl > 1] or [t for _, t in stack]

        end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
        blocks.append({
            "title": title,
            "raw_heading": match.group(0).strip(),
            "level": level,
            "heading_path": " > ".join(path_parts),
            "content": text[match.end():end],
        })

    return blocks


def _find_tables(text: str) -> list[tuple[list[str], list[list[str]]]]:
    """Locate pipe tables and return ``(headers, rows)`` for each.

    A table is only recognised when a header row is followed by a divider row;
    that requirement keeps prose containing pipes from being misread as tabular
    data.
    """
    tables: list[tuple[list[str], list[list[str]]]] = []
    lines = text.splitlines()
    index = 0

    while index < len(lines) - 1:
        if _TABLE_ROW.match(lines[index]) and _TABLE_DIVIDER.match(lines[index + 1]):
            headers = _cells(lines[index])
            rows: list[list[str]] = []
            cursor = index + 2
            while cursor < len(lines) and _TABLE_ROW.match(lines[cursor]):
                rows.append(_cells(lines[cursor]))
                cursor += 1
            tables.append((headers, rows))
            index = cursor
        else:
            index += 1

    return tables


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


register("markdown", MarkdownExtractor)
