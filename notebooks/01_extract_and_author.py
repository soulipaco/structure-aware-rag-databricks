# Databricks notebook source
# MAGIC %md
# MAGIC # 1 — Extract and author
# MAGIC
# MAGIC Reads source documents from the governed landing zone, extracts them with
# MAGIC file-aware extractors, validates quality, detects cross-document
# MAGIC references, and writes authored knowledge-base documents.
# MAGIC
# MAGIC This notebook writes **no tables and creates no index** — that is
# MAGIC `02_ingest_and_index`. Splitting them means authoring can be reviewed and
# MAGIC re-run without touching the index, and the index can be rebuilt without
# MAGIC re-running extraction.
# MAGIC
# MAGIC **Every parameter is a widget.** Nothing about a workspace, catalog, or
# MAGIC endpoint is hard-coded, so the same notebook runs against any environment.
# MAGIC
# MAGIC Start with `dry_run=true`: it reports exactly what would happen and writes
# MAGIC nothing.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Parameters

# COMMAND ----------

dbutils.widgets.text("landing_root", "/Volumes/portfolio_catalog/knowledge_base/raw_documents", "Landing zone")
dbutils.widgets.text("kb_root", "/Volumes/portfolio_catalog/knowledge_base/authored", "Authored KB output")
dbutils.widgets.text("state_root", "/Volumes/portfolio_catalog/knowledge_base/state", "Run state")
dbutils.widgets.text("project_id", "example_project", "Project id")
dbutils.widgets.text("collection_id", "example_collection", "Collection id")
dbutils.widgets.dropdown(
    "mode",
    "full",
    ["full", "selected_folders", "reprocess_failed", "reprocess_stale", "discovery_only"],
    "Processing mode",
)
dbutils.widgets.text("selected_folders", "", "Folders (comma-separated, for selected_folders)")
dbutils.widgets.dropdown("dry_run", "true", ["true", "false"], "Dry run")
dbutils.widgets.dropdown("force_reprocess", "false", ["true", "false"], "Force reprocess")

# COMMAND ----------

import sys

# Point at wherever this repository is checked out in the workspace.
REPO_SRC = "/Workspace/Repos/<your-repo>/structured-kb/src"
if REPO_SRC not in sys.path:
    sys.path.insert(0, REPO_SRC)

from structured_kb import authoring, discovery, planning, quality, relations
from structured_kb.config import Settings
from structured_kb.extraction import base as extractors
from structured_kb.observability import RunRecorder

settings = Settings(
    landing_root=dbutils.widgets.get("landing_root"),
    kb_root=dbutils.widgets.get("kb_root"),
    state_root=dbutils.widgets.get("state_root"),
    project_id=dbutils.widgets.get("project_id"),
    collection_id=dbutils.widgets.get("collection_id"),
    dry_run=dbutils.widgets.get("dry_run") == "true",
    force_reprocess=dbutils.widgets.get("force_reprocess") == "true",
)

problems = settings.validate()
if problems:
    raise ValueError("Invalid settings: " + "; ".join(problems))

for key, value in sorted(settings.redacted().items()):
    print(f"{key:<24} {value!r}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stage 1 — discovery
# MAGIC
# MAGIC Read-only. Safe to run at any time, and the cheapest way to answer "what
# MAGIC would this run do?".

# COMMAND ----------

recorder = RunRecorder(
    project_id=settings.project_id, collection_id=settings.collection_id
)

manifest = discovery.discover(settings.landing_root)
print(discovery.summarise(manifest))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stage 2 — planning
# MAGIC
# MAGIC One decision per file. Check the skip reasons before proceeding: skips
# MAGIC because content is unchanged are a healthy incremental run, skips because
# MAGIC an extractor is missing are an incident, and they look identical in a
# MAGIC total count.

# COMMAND ----------

folders = [f.strip() for f in dbutils.widgets.get("selected_folders").split(",") if f.strip()]
state_path = f"{settings.state_root}/extraction_state.json"
state = planning.load_state(state_path)

plan = planning.plan(
    manifest,
    state=state,
    mode=dbutils.widgets.get("mode"),
    force=settings.force_reprocess,
    selected_folders=folders or None,
    extractor_versions=extractors.versions(),
)
print(planning.explain(plan))

unavailable = extractors.missing({p.extractor for p in plan if p.extractor})
if unavailable:
    print(f"\nNo extractor registered for: {', '.join(sorted(unavailable))}")
    print("Those files will not be processed. See docs/roadmap.md.")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stages 3-5 — extract, validate, detect references
# MAGIC
# MAGIC Per-document failures are collected, not raised: one unreadable file must
# MAGIC not abandon the rest of the corpus.

# COMMAND ----------

extractions, reports, reference_sets, failures = [], [], [], []
titles = {}

for entry in planning.ordered(plan):
    extractor = extractors.get(entry.extractor or "")
    if extractor is None:
        failures.append((entry.relative_path, f"no extractor: {entry.extractor}"))
        continue

    path = f"{settings.landing_root}/{entry.relative_path}"
    try:
        result = extractor.extract(path, entry)
    except Exception as exc:
        failures.append((entry.relative_path, f"{type(exc).__name__}: {exc}"))
        recorder.log("extraction", "ERROR", f"{entry.relative_path}: {exc}")
        state[entry.source_id] = {
            "source_id": entry.source_id,
            "status": "failed",
            "content_hash": next(
                (m.content_hash for m in manifest if m.source_id == entry.source_id), None
            ),
            "extractor_version": entry.extractor_version,
            "error": str(exc),
        }
        continue

    extractions.append(result)
    titles[result.source_id] = result.file_name
    reports.append(quality.validate(result))
    reference_sets.append(relations.detect(result))
    state[entry.source_id] = {
        "source_id": entry.source_id,
        "status": "completed",
        "content_hash": next(
            (m.content_hash for m in manifest if m.source_id == entry.source_id), None
        ),
        "extractor_version": entry.extractor_version,
        "quality_status": reports[-1].status,
    }

print(f"Extracted {len(extractions)}, failed {len(failures)}")
print()
print(quality.coverage(reports))

if failures:
    print(f"\nFailures ({len(failures)}):")
    for name, reason in failures:
        print(f"  {name}: {reason}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stage 6 — resolve references
# MAGIC
# MAGIC Separate from detection because resolution needs every document's title,
# MAGIC which does not exist until the loop above finishes. Ambiguous candidates
# MAGIC stay unresolved: a wrong edge sends context assembly to an unrelated
# MAGIC document with full confidence, which is worse than a missing one.

# COMMAND ----------

reference_sets = relations.resolve(reference_sets, titles)

resolved = sum(len(r.resolved) for r in reference_sets)
unresolved = sum(len(r.unresolved) for r in reference_sets)
print(f"{resolved} resolved edge(s), {unresolved} unresolved candidate(s)")

edges = relations.graph(reference_sets)
for source, targets in list(edges.items())[:20]:
    print(f"  {titles.get(source, source)} -> {[titles.get(t, t) for t in targets]}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Stage 7 — author
# MAGIC
# MAGIC Provenance goes into structured front matter, never into the body. Body
# MAGIC prose becomes retrievable chunks, so metadata written as body sections
# MAGIC would put a near-identical block into every document and compete with
# MAGIC real content for every query.

# COMMAND ----------

quality_by_source = {r.source_id: r for r in reports}
references_by_source = {r.source_id: r for r in reference_sets}

documents = []
for result in extractions:
    documents.extend(
        authoring.author(
            result,
            quality=quality_by_source.get(result.source_id),
            references=references_by_source.get(result.source_id),
            project_id=settings.project_id,
            collection_id=settings.collection_id,
        )
    )

written = authoring.write(documents, settings.kb_root, dry_run=settings.dry_run)
print(f"{'Would write' if settings.dry_run else 'Wrote'} {len(written)} document(s)")

if documents:
    print("\nExample authored document:\n")
    print(authoring.render(documents[0])[:1200])

# COMMAND ----------

# MAGIC %md
# MAGIC ## Finish

# COMMAND ----------

if not settings.dry_run:
    planning.save_state(state, state_path)
    print("Run state saved — the next run will skip unchanged sources.")
else:
    print("Dry run — no state saved, nothing written.")

recorder.flush()
print(recorder.summary())
print("\nNext: run 02_ingest_and_index against the same kb_root.")
