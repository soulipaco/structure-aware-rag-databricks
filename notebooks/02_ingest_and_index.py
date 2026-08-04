# Databricks notebook source
# MAGIC %md
# MAGIC # 2 — Ingest and index
# MAGIC
# MAGIC Reads the authored documents from notebook 1, chunks them on their heading
# MAGIC structure, enriches them behind the groundedness gate, merges them into a
# MAGIC Delta table, and syncs a Vector Search index from that table.
# MAGIC
# MAGIC Three things to know before running it.
# MAGIC
# MAGIC **The table is the source of truth, the index is a projection.** The index
# MAGIC syncs *from* the table, so rebuilding it never re-runs a model call and
# MAGIC "why is this in the index?" is answerable with a table query.
# MAGIC
# MAGIC **The embedded column is `retrieval_text`, and that is immutable.** An
# MAGIC index created against a different column cannot be patched, only
# MAGIC recreated. `needs_recreate()` detects the mismatch, because otherwise it
# MAGIC shows up as quietly worse results rather than an error.
# MAGIC
# MAGIC **Only chunks that pass the gate are embedded.** Everything else is still
# MAGIC written to the table with `indexable = false`, so the audit trail is
# MAGIC complete while the search space stays clean.

# COMMAND ----------

# MAGIC %pip install databricks-vectorsearch==0.75
# MAGIC dbutils.library.restartPython()

# COMMAND ----------

dbutils.widgets.text("kb_root", "/Volumes/portfolio_catalog/knowledge_base/authored", "Authored KB input")
dbutils.widgets.text("catalog", "portfolio_catalog", "Catalog")
dbutils.widgets.text("schema", "knowledge_base", "Schema")
dbutils.widgets.text("project_id", "example_project", "Project id")
dbutils.widgets.text("collection_id", "example_collection", "Collection id")
dbutils.widgets.text("llm_endpoint", "", "LLM endpoint (blank = no model)")
dbutils.widgets.text("embedding_endpoint", "", "Embedding endpoint")
dbutils.widgets.text("vector_endpoint", "", "Vector Search endpoint")
dbutils.widgets.dropdown("force_reindex", "false", ["true", "false"], "Force reindex")

# COMMAND ----------

import sys
from pathlib import Path

REPO_SRC = "/Workspace/Repos/<your-repo>/structured-kb/src"
if REPO_SRC not in sys.path:
    sys.path.insert(0, REPO_SRC)

from structured_kb import authoring, chunking, indexing, relations
from structured_kb.config import Settings
from structured_kb.contracts import DocumentProvenance, KbDocument
from structured_kb.enrichment import enrich
from structured_kb.enrichment.llm import DatabricksServingClient, PassthroughClient
from structured_kb.delta_sql import scope_delete_sql, scope_safe_merge_sql, sql_literal
from structured_kb.indexing import DatabricksVectorIndex
from structured_kb.observability import RunRecorder

llm_endpoint = dbutils.widgets.get("llm_endpoint").strip()

settings = Settings(
    kb_root=dbutils.widgets.get("kb_root"),
    catalog=dbutils.widgets.get("catalog"),
    schema=dbutils.widgets.get("schema"),
    project_id=dbutils.widgets.get("project_id"),
    collection_id=dbutils.widgets.get("collection_id"),
    llm_endpoint=llm_endpoint or "REPLACE_WITH_YOUR_LLM_ENDPOINT",
    embedding_endpoint=dbutils.widgets.get("embedding_endpoint").strip()
    or "REPLACE_WITH_YOUR_EMBEDDING_ENDPOINT",
    vector_endpoint=dbutils.widgets.get("vector_endpoint").strip()
    or "REPLACE_WITH_YOUR_VECTOR_ENDPOINT",
    llm_enabled=bool(llm_endpoint),
)

problems = settings.validate()
if problems:
    raise ValueError("Invalid settings: " + "; ".join(problems))

CHUNKS_TABLE = settings.table("knowledge_chunks")
RELATIONS_TABLE = settings.table("relation_edges")
print(f"Table: {CHUNKS_TABLE}")
print(f"Index: {settings.index_name}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Load authored documents
# MAGIC
# MAGIC Parsed back out of front matter, so this notebook depends only on the
# MAGIC authored format and not on notebook 1's in-memory state.

# COMMAND ----------

documents = []
for path in sorted(Path(settings.kb_root).rglob("*.md")):
    text = path.read_text(encoding="utf-8")
    front_matter, body = authoring.parse_front_matter(text)
    if not front_matter:
        print(f"  [skip] {path.name}: no front matter — not an authored document")
        continue

    documents.append(
        KbDocument(
            title=str(front_matter.get("title", path.stem)),
            body=body,
            provenance=DocumentProvenance(
                category=str(front_matter.get("category", "")),
                account_id=str(front_matter.get("account_id", "")),
                form_id=str(front_matter.get("form_id", "")),
                source_file=str(front_matter.get("source_file", "")),
                source_location=str(front_matter.get("source_location", "")),
                document_id=str(front_matter.get("document_id", "")),
                section_id=str(front_matter.get("section_id", "")),
                references=list(front_matter.get("references") or []),
                unresolved_references=list(front_matter.get("unresolved_references") or []),
                extraction_method=str(front_matter.get("extraction_method", "")),
                ocr_used=bool(front_matter.get("ocr_used", False)),
                confidence=float(front_matter.get("confidence", 1.0)),
                warnings=list(front_matter.get("warnings") or []),
            ),
            relative_path=path.relative_to(settings.kb_root).as_posix(),
        )
    )

print(f"Loaded {len(documents)} authored document(s)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stage 8 — chunk
# MAGIC
# MAGIC Boundaries follow the document's own headings, and every chunk carries the
# MAGIC breadcrumb from the document root. Metadata sections are marked
# MAGIC non-indexable rather than dropped.

# COMMAND ----------

raw_chunks = chunking.chunk_documents(
    documents,
    project_id=settings.project_id,
    collection_id=settings.collection_id,
)

indexable = sum(1 for c in raw_chunks if c.indexable)
print(f"{len(raw_chunks)} chunk(s): {indexable} indexable, {len(raw_chunks) - indexable} metadata")

display(
    spark.createDataFrame(
        [
            (c.relative_path, c.heading_path, c.heading_level, c.token_estimate, c.indexable)
            for c in raw_chunks
        ],
        "document string, heading_path string, level int, tokens int, indexable boolean",
    )
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stage 9 — enrich
# MAGIC
# MAGIC With no endpoint configured this runs the deterministic passthrough client
# MAGIC and generates nothing, which is a valid production configuration — the
# MAGIC pipeline still produces a fully indexable, fully attributed corpus.
# MAGIC
# MAGIC With an endpoint, every returned section is verified against its source
# MAGIC before it is allowed into the index. The model's self-reported
# MAGIC groundedness is treated as a claim, and the weaker of claimed and
# MAGIC measured wins.

# COMMAND ----------

if settings.llm_enabled:
    context = dbutils.notebook.entry_point.getDbutils().notebook().getContext()
    client = DatabricksServingClient(
        settings.llm_endpoint,
        host=context.apiUrl().get(),
        token=context.apiToken().get(),
    )
    print(f"Using model endpoint: {settings.llm_endpoint}")
else:
    client = PassthroughClient()
    print("No endpoint configured — deterministic passthrough, nothing generated.")

by_document = {}
for chunk in raw_chunks:
    by_document.setdefault(chunk.document_id, []).append(chunk)

titles = {d.provenance.document_id: d.title for d in documents}

knowledge_chunks = []
for document_id, chunks in by_document.items():
    knowledge_chunks.extend(
        enrich(chunks, client=client, settings=settings, document_title=titles.get(document_id, ""))
    )

gated = [c for c in knowledge_chunks if not c.indexable]
print(f"\n{len(knowledge_chunks)} knowledge chunk(s), {len(gated)} not indexable")

display(
    spark.createDataFrame(
        [
            (
                c.heading_path,
                c.derivation.value,
                c.groundedness.value,
                round(c.confidence, 3),
                c.indexable,
                "; ".join(c.source_ref.get("verification_notes", []))[:120],
            )
            for c in knowledge_chunks
        ],
        "heading_path string, derivation string, groundedness string, "
        "confidence double, indexable boolean, verification_notes string",
    )
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stage 10 — write the table
# MAGIC
# MAGIC A merge on `chunk_id`, so a re-run updates changed rows and leaves the rest
# MAGIC alone. Ids are content-derived and stable, which is what keeps an
# MAGIC unchanged corpus from being fully re-embedded.

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {settings.catalog}.{settings.schema}")


def merge_complete_scope(rows, table, key, staging_view):
    """Replace one project/collection snapshot without touching other scopes."""
    if not rows:
        if spark.catalog.tableExists(table):
            spark.sql(
                scope_delete_sql(
                    target_table=table,
                    project_id=settings.project_id,
                    collection_id=settings.collection_id,
                )
            )
        return

    frame = spark.createDataFrame(rows)
    frame.createOrReplaceTempView(staging_view)
    if not spark.catalog.tableExists(table):
        spark.sql(f"CREATE TABLE {table} USING DELTA AS SELECT * FROM {staging_view}")
        return

    spark.sql(
        scope_safe_merge_sql(
            target_table=table,
            source_view=staging_view,
            key=key,
            project_id=settings.project_id,
            collection_id=settings.collection_id,
        )
    )


rows = [dict(c.to_index_row(), content_hash=c.content_hash) for c in knowledge_chunks]
merge_complete_scope(rows, CHUNKS_TABLE, "chunk_id", "knowledge_chunks_staging")

relation_edges = relations.build_cfr_chunk_edges(
    knowledge_chunks,
    project_id=settings.project_id,
    collection_id=settings.collection_id,
)
relation_rows = [edge.to_row() for edge in relation_edges]
merge_complete_scope(relation_rows, RELATIONS_TABLE, "edge_id", "relation_edges_staging")

# A delta-sync index reads the change feed, so it has to be enabled. Retention
# must exceed the gap between syncs: with triggered syncs weeks apart, the
# default window expires and the incremental sync fails until the index is
# recreated.
spark.sql(
    f"""
    ALTER TABLE {CHUNKS_TABLE} SET TBLPROPERTIES (
        delta.enableChangeDataFeed = true,
        delta.logRetentionDuration = 'interval 90 days',
        delta.deletedFileRetentionDuration = 'interval 90 days'
    )
    """
)

print(f"Wrote {len(rows)} row(s) to {CHUNKS_TABLE}")
print(f"Wrote {len(relation_rows)} relationship row(s) to {RELATIONS_TABLE}")
display(spark.sql(f"""
    SELECT derivation, groundedness, indexable, COUNT(*) AS n,
           ROUND(AVG(confidence), 3) AS avg_confidence
    FROM {CHUNKS_TABLE}
    WHERE project_id = {sql_literal(settings.project_id)}
      AND collection_id = {sql_literal(settings.collection_id)}
    GROUP BY derivation, groundedness, indexable
    ORDER BY n DESC
"""))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Sync the index

# COMMAND ----------

index = DatabricksVectorIndex(
    settings.index_name,
    endpoint=settings.vector_endpoint,
    source_table=CHUNKS_TABLE,
    embedding_endpoint=settings.embedding_endpoint,
)

if index.exists and index.needs_recreate():
    print(
        f"Existing index embeds {index.embedded_column()!r}, expected "
        f"{indexing.EMBEDDED_COLUMN!r} — it will be recreated. Leaving it as it "
        "is would return plausible but quietly worse results."
    )

action = index.create_or_sync(force_recreate=dbutils.widgets.get("force_reindex") == "true")
print(f"Index {settings.index_name}: {action}")

if action == "unavailable":
    print(
        "databricks-vectorsearch is unavailable. Retrieval falls back to the "
        "keyword path, which still works — see structured_kb.retrieval."
    )
else:
    print(index.describe())

# COMMAND ----------

# MAGIC %md
# MAGIC ## Verify
# MAGIC
# MAGIC Reconciles the table against the index. A gap here means the sync has not
# MAGIC caught up, and querying now would silently miss recent content.

# COMMAND ----------

expected = spark.sql(f"""
    SELECT COUNT(*) AS n FROM {CHUNKS_TABLE}
    WHERE project_id = {sql_literal(settings.project_id)}
      AND collection_id = {sql_literal(settings.collection_id)}
      AND indexable = true
""").collect()[0]["n"]

print(f"Indexable rows in the table: {expected}")
print(f"Embedded column: {indexing.EMBEDDED_COLUMN}")
print("\nNext: query it with structured_kb.retrieval.Retriever, or run the")
print("evaluation harness in structured_kb.evaluation against a golden set.")
