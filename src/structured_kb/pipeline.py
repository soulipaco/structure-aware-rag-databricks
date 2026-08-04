"""Pipeline orchestration.

Runs the stages in order and returns a report. The orchestrator holds the
sequence and the bookkeeping; every decision lives in the stage module that owns
it, so this file stays readable as the pipeline grows.

Stage order, and why it is this order:

1. **discover** — catalogue the landing zone. Read-only.
2. **plan** — decide per file. Consults prior run state, so unchanged files cost
   nothing.
3. **extract** — file-aware parsing into a common contract.
4. **validate** — deterministic checks, before any model spend.
5. **detect references** — cheap, per document.
6. **resolve references** — needs the whole corpus, so it runs after the loop.
7. **author** — provenance into front matter, content into the body.
8. **chunk** — heading-bounded, breadcrumb-carrying.
9. **enrich** — model normalisation behind the verified groundedness gate.
10. **index** — merge to table, sync index from table.

Steps 4 and 5 run before authoring because their output *is* part of a
document's provenance. Step 6 is separate from step 5 because resolution needs
every document's title, which does not exist until the loop finishes.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import authoring, chunking, discovery, indexing, planning, quality, relations
from .config import Settings
from .contracts import (
    DiscoveredFile,
    ExtractionResult,
    KbDocument,
    KnowledgeChunk,
    PlanEntry,
    QualityReport,
    RawChunk,
    ReferenceSet,
    RelationEdge,
    stable_id,
)
from .enrichment import enrich
from .enrichment.llm import LLMClient, PassthroughClient
from .extraction import base as extractors
from .indexing import (
    IndexingReport,
    InMemoryTableStore,
    LocalVectorIndex,
    TableStore,
    VectorIndex,
)
from .observability import RunRecorder

LOGGER = logging.getLogger(__name__)

CHUNKS_TABLE = "knowledge_chunks"
RELATIONS_TABLE = "relation_edges"


@dataclass
class PipelineReport:
    """Everything one run produced, for inspection and assertions."""

    batch_id: str
    manifest: list[DiscoveredFile] = field(default_factory=list)
    plan: list[PlanEntry] = field(default_factory=list)
    extractions: list[ExtractionResult] = field(default_factory=list)
    quality_reports: list[QualityReport] = field(default_factory=list)
    reference_sets: list[ReferenceSet] = field(default_factory=list)
    relation_edges: list[RelationEdge] = field(default_factory=list)
    relation_merge_stats: dict[str, int] = field(default_factory=dict)
    documents: list[KbDocument] = field(default_factory=list)
    raw_chunks: list[RawChunk] = field(default_factory=list)
    knowledge_chunks: list[KnowledgeChunk] = field(default_factory=list)
    indexing: IndexingReport | None = None
    written_paths: list[str] = field(default_factory=list)
    failures: list[tuple[str, str]] = field(default_factory=list)
    duration_ms: int = 0

    @property
    def indexable_chunks(self) -> list[KnowledgeChunk]:
        return [c for c in self.knowledge_chunks if c.indexable]

    def summary(self) -> str:
        lines = [
            f"Batch {self.batch_id} finished in {self.duration_ms} ms",
            "",
            f"  discovered      {len(self.manifest):>5} file(s)",
            f"  planned         {sum(1 for p in self.plan if p.action == 'extract'):>5} to extract, "
            f"{sum(1 for p in self.plan if p.action == 'skip')} skipped",
            f"  extracted       {len(self.extractions):>5} document(s)",
            f"  authored        {len(self.documents):>5} knowledge-base document(s)",
            f"  raw chunks      {len(self.raw_chunks):>5}",
            f"  knowledge chunks{len(self.knowledge_chunks):>5} "
            f"({len(self.indexable_chunks)} indexable)",
        ]

        resolved = sum(len(r.resolved) for r in self.reference_sets)
        unresolved = sum(len(r.unresolved) for r in self.reference_sets)
        lines.append(f"  references      {resolved:>5} resolved, {unresolved} unresolved candidates")
        if self.relation_edges:
            edge_statuses: dict[str, int] = {}
            for edge in self.relation_edges:
                edge_statuses[edge.resolution_status] = (
                    edge_statuses.get(edge.resolution_status, 0) + 1
                )
            lines.append(
                "  CFR edges       "
                + ", ".join(
                    f"{count} {status}"
                    for status, count in sorted(edge_statuses.items())
                )
            )

        if self.quality_reports:
            statuses: dict[str, int] = {}
            for report in self.quality_reports:
                statuses[report.status] = statuses.get(report.status, 0) + 1
            lines.append(
                "  quality         "
                + ", ".join(f"{count} {status}" for status, count in sorted(statuses.items()))
            )

        if self.indexing:
            lines.extend(["", self.indexing.summary()])

        if self.failures:
            lines.extend(["", f"Failures ({len(self.failures)}):"])
            for name, reason in self.failures[:10]:
                lines.append(f"  {name}: {reason}")

        return "\n".join(lines)


def run(
    settings: Settings,
    *,
    client: LLMClient | None = None,
    store: TableStore | None = None,
    index: VectorIndex | None = None,
    recorder: RunRecorder | None = None,
    mode: str = "full",
    guidance: str = "",
) -> PipelineReport:
    """Run the pipeline end to end.

    Args:
        settings: Resolved configuration.
        client: Model client. Defaults to :class:`PassthroughClient`, so the
            default run generates nothing and calls no service.
        store: Table store. Defaults to an in-memory store.
        index: Search index. Defaults to :class:`LocalVectorIndex`.
        recorder: Run telemetry. Created if not supplied.
        mode: Planning mode; see :data:`structured_kb.planning.MODES`.
        guidance: Optional corpus context passed to enrichment prompts.

    Returns:
        A :class:`PipelineReport`. Per-document failures are collected rather
        than raised: one unreadable file must not abandon a 1,000-file corpus.
    """
    started = time.monotonic()

    problems = settings.validate()
    if problems:
        raise ValueError("Invalid settings: " + "; ".join(problems))

    client = client or PassthroughClient()
    store = store or InMemoryTableStore()
    index = index or LocalVectorIndex(settings.index_name)
    recorder = recorder or RunRecorder(
        project_id=settings.project_id, collection_id=settings.collection_id
    )
    report = PipelineReport(batch_id=recorder.batch_id)

    if not settings.dry_run:
        settings.ensure_dirs()

    # -- 1. discover -------------------------------------------------------
    report.manifest = discovery.discover(settings.landing_root)
    recorder.log("discovery", "INFO", f"catalogued {len(report.manifest)} file(s)")

    if not settings.dry_run:
        discovery.write_manifest(
            report.manifest, Path(settings.state_root) / "discovery_manifest.json"
        )

    # -- 2. plan -----------------------------------------------------------
    state_path = Path(settings.state_root) / "extraction_state.json"
    state = planning.load_state(state_path)

    report.plan = planning.plan(
        report.manifest,
        state=state,
        mode=mode,
        force=settings.force_reprocess,
        extractor_versions=extractors.versions(),
    )
    recorder.log("planning", "INFO", planning.explain(report.plan).splitlines()[0])

    requested = {p.extractor for p in report.plan if p.extractor}
    unavailable = extractors.missing(frozenset(requested))
    if unavailable:
        # Not fatal, and worth saying loudly: those files are silently absent
        # from the index otherwise.
        recorder.log(
            "planning", "WARN",
            f"no extractor registered for: {', '.join(sorted(unavailable))} — "
            "those files will not be processed",
        )

    # -- 3-5. per-document loop --------------------------------------------
    corpus_titles: dict[str, str] = {}

    for entry in planning.ordered(report.plan):
        extractor = extractors.get(entry.extractor or "")
        if extractor is None:
            report.failures.append((entry.relative_path, f"no extractor: {entry.extractor}"))
            continue

        absolute = _absolute_path(settings, entry)
        try:
            result = extractor.extract(absolute, entry)
        except Exception as exc:
            LOGGER.exception("Extraction failed for %s", entry.relative_path)
            report.failures.append((entry.relative_path, f"{type(exc).__name__}: {exc}"))
            recorder.log(
                "extraction", "ERROR", f"failed: {entry.relative_path}: {exc}",
                source_id=entry.source_id,
            )
            state[entry.source_id] = {
                "source_id": entry.source_id,
                "status": "failed",
                "content_hash": _hash_for(report.manifest, entry.source_id),
                "extractor_version": entry.extractor_version,
                "error": str(exc),
            }
            continue

        report.extractions.append(result)
        corpus_titles[result.source_id] = result.file_name

        quality_report = quality.validate(result)
        report.quality_reports.append(quality_report)
        if quality_report.status == "failed":
            recorder.log(
                "quality", "WARN",
                f"{result.file_name}: {'; '.join(quality_report.issues[:2])}",
                source_id=result.source_id,
            )

        report.reference_sets.append(relations.detect(result))

        state[entry.source_id] = {
            "source_id": entry.source_id,
            "status": "completed",
            "content_hash": _hash_for(report.manifest, entry.source_id),
            "extractor_version": entry.extractor_version,
            "quality_status": quality_report.status,
        }

    recorder.log(
        "extraction", "INFO",
        f"extracted {len(report.extractions)} document(s), {len(report.failures)} failure(s)",
    )

    # -- 6. resolve references (needs the whole corpus) --------------------
    report.reference_sets = relations.resolve(report.reference_sets, corpus_titles)
    resolved_total = sum(len(r.resolved) for r in report.reference_sets)
    recorder.log("references", "INFO", f"resolved {resolved_total} cross-document edge(s)")

    # -- 7. author ---------------------------------------------------------
    quality_by_source = {r.source_id: r for r in report.quality_reports}
    references_by_source = {r.source_id: r for r in report.reference_sets}

    for result in report.extractions:
        report.documents.extend(
            authoring.author(
                result,
                quality=quality_by_source.get(result.source_id),
                references=references_by_source.get(result.source_id),
                project_id=settings.project_id,
                collection_id=settings.collection_id,
            )
        )

    report.written_paths = authoring.write(
        report.documents, settings.kb_root, dry_run=settings.dry_run
    )
    recorder.log("authoring", "INFO", f"authored {len(report.documents)} document(s)")

    # -- 8. chunk ----------------------------------------------------------
    report.raw_chunks = chunking.chunk_documents(
        report.documents,
        project_id=settings.project_id,
        collection_id=settings.collection_id,
    )
    indexable_raw = sum(1 for c in report.raw_chunks if c.indexable)
    recorder.log(
        "chunking", "INFO",
        f"{len(report.raw_chunks)} chunk(s), {indexable_raw} indexable, "
        f"{len(report.raw_chunks) - indexable_raw} excluded as metadata",
    )

    # -- 9. enrich ---------------------------------------------------------
    by_document: dict[str, list[RawChunk]] = {}
    for chunk in report.raw_chunks:
        by_document.setdefault(chunk.document_id, []).append(chunk)

    titles = {d.provenance.document_id: d.title for d in report.documents}
    for document_id, chunks in by_document.items():
        report.knowledge_chunks.extend(
            enrich(
                chunks,
                client=client,
                settings=settings,
                document_title=titles.get(document_id, ""),
                guidance=guidance,
            )
        )

    gated = [c for c in report.knowledge_chunks if not c.indexable]
    recorder.log(
        "enrichment", "INFO",
        f"{len(report.knowledge_chunks)} knowledge chunk(s) via {client.name}; "
        f"{len(gated)} not indexable",
    )
    report.relation_edges = relations.build_cfr_chunk_edges(
        report.knowledge_chunks,
        project_id=settings.project_id,
        collection_id=settings.collection_id,
    )

    # -- 10. index ---------------------------------------------------------
    if settings.dry_run:
        recorder.log("indexing", "INFO", "dry run — table and index untouched")
    else:
        relation_rows = [edge.to_row() for edge in report.relation_edges]
        report.relation_merge_stats = store.merge(
            settings.table(RELATIONS_TABLE), relation_rows, key="edge_id"
        )
        deleted_edges = 0
        for result in report.extractions:
            source_document_id = stable_id(result.source_id)
            active_edge_ids = {
                edge.edge_id
                for edge in report.relation_edges
                if edge.source_document_id == source_document_id
            }
            deleted_edges += store.delete_missing(
                settings.table(RELATIONS_TABLE),
                key="edge_id",
                active_keys=active_edge_ids,
                filters={
                    "project_id": settings.project_id,
                    "collection_id": settings.collection_id,
                    "source_document_id": source_document_id,
                },
            )
        report.relation_merge_stats["deleted"] = deleted_edges

        report.indexing = indexing.write_and_sync(
            report.knowledge_chunks,
            store=store,
            index=index,
            table=settings.table(CHUNKS_TABLE),
            scope={
                "project_id": settings.project_id,
                "collection_id": settings.collection_id,
            },
            replace_document_ids={
                stable_id(result.source_id) for result in report.extractions
            },
        )
        for warning in report.indexing.warnings:
            recorder.log("indexing", "WARN", warning)

        planning.save_state(state, state_path)

    report.duration_ms = int((time.monotonic() - started) * 1000)
    recorder.log("indexing", "INFO", f"run complete in {report.duration_ms} ms")
    recorder.flush()
    return report


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _absolute_path(settings: Settings, entry: PlanEntry) -> str:
    return (Path(settings.landing_root) / entry.relative_path).as_posix()


def _hash_for(manifest: Sequence[DiscoveredFile], source_id: str) -> str | None:
    for item in manifest:
        if item.source_id == source_id:
            return item.content_hash
    return None
