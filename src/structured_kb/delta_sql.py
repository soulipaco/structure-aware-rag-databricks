"""Pure SQL generation for scope-safe Databricks Delta snapshot merges."""

from __future__ import annotations

import re

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def quote_identifier(value: str) -> str:
    """Quote a simple or qualified identifier after strict validation."""
    parts = value.split(".")
    if not parts or any(not _IDENTIFIER.fullmatch(part) for part in parts):
        raise ValueError(f"unsafe SQL identifier: {value!r}")
    return ".".join(f"`{part}`" for part in parts)


def sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def scope_safe_merge_sql(
    *,
    target_table: str,
    source_view: str,
    key: str,
    project_id: str,
    collection_id: str,
) -> str:
    """Merge a complete collection snapshot and delete only its stale rows."""
    target = quote_identifier(target_table)
    source = quote_identifier(source_view)
    key_name = quote_identifier(key)
    project = sql_literal(project_id)
    collection = sql_literal(collection_id)
    return f"""MERGE INTO {target} AS target
USING {source} AS source
ON target.{key_name} = source.{key_name}
WHEN MATCHED THEN UPDATE SET *
WHEN NOT MATCHED THEN INSERT *
WHEN NOT MATCHED BY SOURCE
  AND target.`project_id` = {project}
  AND target.`collection_id` = {collection}
THEN DELETE"""


def scope_delete_sql(
    *, target_table: str, project_id: str, collection_id: str
) -> str:
    """Delete one empty collection snapshot without touching neighbouring scopes."""
    return (
        f"DELETE FROM {quote_identifier(target_table)} "
        f"WHERE `project_id` = {sql_literal(project_id)} "
        f"AND `collection_id` = {sql_literal(collection_id)}"
    )
