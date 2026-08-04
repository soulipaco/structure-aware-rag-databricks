"""Scope-safe Delta SQL generation for the Databricks notebook write path."""

from __future__ import annotations

from pathlib import Path

import pytest

from structured_kb.delta_sql import (
    quote_identifier,
    scope_delete_sql,
    scope_safe_merge_sql,
    sql_literal,
)


def test_merge_updates_inserts_and_deletes_only_inside_scope() -> None:
    sql = scope_safe_merge_sql(
        target_table="portfolio_catalog.knowledge_base.knowledge_chunks",
        source_view="knowledge_chunks_staging",
        key="chunk_id",
        project_id="public_demo",
        collection_id="title21",
    )

    assert "WHEN MATCHED THEN UPDATE SET *" in sql
    assert "WHEN NOT MATCHED THEN INSERT *" in sql
    assert "WHEN NOT MATCHED BY SOURCE" in sql
    assert "target.`project_id` = 'public_demo'" in sql
    assert "target.`collection_id` = 'title21'" in sql
    assert "target.`chunk_id` = source.`chunk_id`" in sql


def test_empty_snapshot_delete_is_scope_safe_and_escapes_values() -> None:
    sql = scope_delete_sql(
        target_table="catalog.schema.edges",
        project_id="owner's project",
        collection_id="c1",
    )
    assert "WHERE `project_id` = 'owner''s project'" in sql
    assert "AND `collection_id` = 'c1'" in sql


def test_identifiers_fail_closed() -> None:
    assert quote_identifier("catalog.schema.table") == "`catalog`.`schema`.`table`"
    assert sql_literal("a'b") == "'a''b'"
    with pytest.raises(ValueError, match="unsafe SQL identifier"):
        quote_identifier("catalog.schema.table; DROP TABLE users")


def test_databricks_notebooks_use_merge_and_retain_prior_state() -> None:
    root = Path(__file__).resolve().parents[1]
    ingest = (root / "notebooks" / "02_ingest_and_index.py").read_text(encoding="utf-8")
    extraction = (root / "notebooks" / "01_extract_and_author.py").read_text(
        encoding="utf-8"
    )

    assert '.write.mode("overwrite")' not in ingest
    assert 'mode("errorifexists")' not in ingest
    assert "delta.schema.autoMerge.enabled" not in ingest
    assert "CREATE TABLE {table} USING DELTA AS SELECT" in ingest
    assert "scope_safe_merge_sql(" in ingest
    assert "scope_delete_sql(" in ingest
    assert "state = planning.load_state(state_path)" in extraction
    assert "planning.save_state(state, state_path)" in extraction
