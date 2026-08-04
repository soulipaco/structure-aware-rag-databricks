"""Extractor for ``.json`` sources.

Handles the two shapes that actually turn up in a document corpus: a list of
records (treated as a table) and a nested object (flattened into sections whose
breadcrumb mirrors the key path). Anything else is recorded as a warning rather
than coerced into a shape it does not have.
"""

from __future__ import annotations

import json
from typing import Any

from ..contracts import ExtractionResult, PlanEntry
from .base import BaseExtractor, register, to_markdown_table

#: Values longer than this become their own section instead of a table cell.
_LONG_VALUE_CHARS = 200


class JsonExtractor(BaseExtractor):
    """Structure-preserving extractor for JSON documents."""

    name = "json"
    version = "1.0"
    supports = frozenset({"tables"})

    def extract(self, path: str, entry: PlanEntry) -> ExtractionResult:
        result = self._result(path, entry, "")

        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                payload = json.load(handle)
        except json.JSONDecodeError as exc:
            result.warnings.append(f"invalid JSON: {exc}")
            result.confidence = 0.0
            return result

        if isinstance(payload, list) and payload and all(isinstance(i, dict) for i in payload):
            self._from_records(result, entry, payload)
        elif isinstance(payload, dict):
            self._from_object(result, entry, payload)
        else:
            result.warnings.append(
                f"unsupported JSON shape: {type(payload).__name__} — "
                "expected a list of objects or a nested object"
            )
            result.confidence = 0.2
            result.text = json.dumps(payload, indent=2, ensure_ascii=False)[:4000]
            return result

        result.text = "\n\n".join(f"## {s.title}\n\n{s.content}" for s in result.sections)
        result.confidence = 0.9 if result.sections else 0.3
        return result

    # -- shapes ------------------------------------------------------------

    def _from_records(
        self, result: ExtractionResult, entry: PlanEntry, records: list[dict[str, Any]]
    ) -> None:
        """A list of objects is a table: union the keys, one row per record."""
        headers: list[str] = []
        for record in records:
            for key in record:
                if key not in headers:
                    headers.append(key)

        rows = [[_scalar(record.get(h, "")) for h in headers] for record in records]

        result.tables.append(
            self._table(
                entry, headers=headers, rows=rows,
                location=f"file:{entry.file_name}", index=0, caption=entry.file_name,
            )
        )
        result.sections.append(
            self._section(
                entry,
                title=entry.file_name,
                content=to_markdown_table(headers, rows),
                location=f"file:{entry.file_name}",
                level=1,
                heading_path=entry.file_name,
                index=0,
            )
        )
        result.metadata["record_count"] = len(records)

    def _from_object(
        self, result: ExtractionResult, entry: PlanEntry, payload: dict[str, Any]
    ) -> None:
        """Flatten a nested object; the key path becomes the heading path."""
        for index, (key_path, level, text) in enumerate(_walk(payload, entry.file_name)):
            result.sections.append(
                self._section(
                    entry,
                    title=key_path.split(" > ")[-1],
                    content=text,
                    location=f"key:{key_path}",
                    level=level,
                    heading_path=key_path,
                    index=index,
                )
            )
        result.metadata["top_level_keys"] = list(payload)


def _walk(
    node: Any, prefix: str, level: int = 1, depth: int = 0
) -> list[tuple[str, int, str]]:
    """Depth-first flatten into ``(heading_path, level, rendered_text)``.

    Scalar-only sub-objects are rendered as a small key/value table rather than
    exploded into one section per field, which keeps related settings together.
    """
    if depth > 6:
        return [(prefix, level, json.dumps(node, ensure_ascii=False)[:1000])]

    out: list[tuple[str, int, str]] = []

    if isinstance(node, dict):
        scalars = {k: v for k, v in node.items() if not isinstance(v, (dict, list))}
        nested = {k: v for k, v in node.items() if isinstance(v, (dict, list))}

        long_scalars = {
            k: v for k, v in scalars.items()
            if isinstance(v, str) and len(v) > _LONG_VALUE_CHARS
        }
        short_scalars = {k: v for k, v in scalars.items() if k not in long_scalars}

        if short_scalars:
            out.append((
                prefix,
                level,
                to_markdown_table(["field", "value"], [[k, _scalar(v)] for k, v in short_scalars.items()]),
            ))
        for key, scalar_value in long_scalars.items():
            out.append((f"{prefix} > {key}", level + 1, str(scalar_value)))
        for key, nested_value in nested.items():
            out.extend(_walk(nested_value, f"{prefix} > {key}", level + 1, depth + 1))

    elif isinstance(node, list):
        if node and all(isinstance(i, dict) for i in node):
            headers: list[str] = []
            for item in node:
                for key in item:
                    if key not in headers:
                        headers.append(key)
            rows = [[_scalar(i.get(h, "")) for h in headers] for i in node]
            out.append((prefix, level, to_markdown_table(headers, rows)))
        else:
            bullets = "\n".join(f"- {_scalar(i)}" for i in node)
            out.append((prefix, level, bullets))

    else:
        out.append((prefix, level, _scalar(node)))

    return [(p, lvl, text) for p, lvl, text in out if text.strip()]


def _scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


register("json", JsonExtractor)
