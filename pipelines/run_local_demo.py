"""End-to-end local demonstration.

Runs every stage of the pipeline on the synthetic corpus, with no Databricks
workspace, no model endpoint, and no network access. Everything it prints is
produced by the real code paths — the only substitutions are the in-process
index and the passthrough model client, both of which implement the same
protocols as their production adapters.

Run it::

    python pipelines/run_local_demo.py
    python pipelines/run_local_demo.py --keep      # leave output on disk
    python pipelines/run_local_demo.py --verbose   # per-stage logging
"""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
import tempfile
from pathlib import Path

# Allow running from a clone without installing the package first.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from structured_kb import Settings, RetrievalScope, Retriever, assemble_context  # noqa: E402
from structured_kb import pipeline  # noqa: E402
from structured_kb.chunking import SectionTree  # noqa: E402
from structured_kb.demo import (  # noqa: E402
    GOLDEN_QUERIES,
    OUT_OF_SCOPE_QUERIES,
    SyntheticCorpus,
)
from structured_kb.evaluation import evaluate  # noqa: E402
from structured_kb.indexing import InMemoryTableStore, LocalVectorIndex  # noqa: E402
from structured_kb.observability import MemorySink, RunRecorder  # noqa: E402
from structured_kb.sources import LocalDirectorySource  # noqa: E402

RULE = "=" * 78


def banner(title: str) -> None:
    print(f"\n{RULE}\n  {title}\n{RULE}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="keep the working directory")
    parser.add_argument("--verbose", action="store_true", help="enable stage logging")
    parser.add_argument("--workdir", default="", help="use this directory instead of a temp one")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="  %(levelname)-5s %(name)s: %(message)s",
    )

    workdir = Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix="structured_kb_"))
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        return _run(workdir)
    finally:
        if args.keep or args.workdir:
            print(f"\nOutput kept at: {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)


def _run(workdir: Path) -> int:
    settings = Settings(
        landing_root=(workdir / "landing").as_posix(),
        extracted_root=(workdir / "extracted").as_posix(),
        kb_root=(workdir / "knowledge_base").as_posix(),
        state_root=(workdir / "state").as_posix(),
        project_id="example_project",
        collection_id="example_collection",
        # Left false: the demo must run with no endpoint and no credentials.
        llm_enabled=False,
    )

    # -- 0. stage the corpus ----------------------------------------------
    banner("0. Source transfer into the governed landing zone")
    staging = workdir / "upstream"
    corpus = SyntheticCorpus()
    written = corpus.materialise(staging)
    print(f"Synthetic corpus: {len(written)} file(s)")
    print(f"Licence: {corpus.license_note}")

    connector = LocalDirectorySource(staging)
    transfer = connector.transfer(settings.landing_root)
    print()
    print(transfer.summary())

    # -- 1-10. the pipeline -----------------------------------------------
    banner("1-10. Pipeline")
    sink = MemorySink()
    store = InMemoryTableStore()
    index = LocalVectorIndex(settings.index_name)
    recorder = RunRecorder(
        project_id=settings.project_id,
        collection_id=settings.collection_id,
        sink=sink,
    )

    report = pipeline.run(
        settings,
        store=store,
        index=index,
        recorder=recorder,
        guidance=(
            "Internal service-desk reference material. Queries come from agents "
            "checking a procedure mid-conversation."
        ),
    )
    print(report.summary())

    # -- provenance --------------------------------------------------------
    banner("Provenance: how each chunk came to exist")
    by_derivation: dict[str, int] = {}
    by_groundedness: dict[str, int] = {}
    for chunk in report.knowledge_chunks:
        by_derivation[chunk.derivation.value] = by_derivation.get(chunk.derivation.value, 0) + 1
        by_groundedness[chunk.groundedness.value] = by_groundedness.get(chunk.groundedness.value, 0) + 1

    print("Derivation:")
    for name, count in sorted(by_derivation.items()):
        print(f"  {name:<16} {count:>4}")
    print("Groundedness:")
    for name, count in sorted(by_groundedness.items()):
        print(f"  {name:<16} {count:>4}")

    excluded = [c for c in report.knowledge_chunks if not c.indexable]
    print(f"\nExcluded from the index: {len(excluded)} chunk(s)")
    for chunk in excluded[:6]:
        print(f"  [{chunk.groundedness.value:<14}] {chunk.heading_path or chunk.title}")
    if len(excluded) > 6:
        print(f"  ... and {len(excluded) - 6} more")

    # -- document structure ------------------------------------------------
    banner("Recovered document structure")
    documents: dict[str, list] = {}
    for chunk in report.raw_chunks:
        documents.setdefault(chunk.relative_path, []).append(chunk)

    for path, chunks in sorted(documents.items())[:3]:
        print(f"\n{path}")
        print(SectionTree(chunks).outline())

    # -- cross-document references -----------------------------------------
    banner("Cross-document references")
    for reference_set in report.reference_sets:
        if reference_set.resolved or reference_set.unresolved:
            print(f"\n{reference_set.file_name}")
            for edge in reference_set.resolved:
                print(f"  resolved   -> {edge['mention']}  ({edge['method']})")
            for candidate in reference_set.unresolved[:4]:
                print(f"  unresolved -> {candidate}")

    # -- retrieval ---------------------------------------------------------
    banner("Retrieval")
    rows = store.read(settings.table(pipeline.CHUNKS_TABLE))
    retriever = Retriever(index=index, settings=settings, rows=rows)
    scope = RetrievalScope(
        project_id=settings.project_id, collection_id=settings.collection_id
    )

    # This query is the whole argument for hierarchical expansion: the response
    # target is in the parent section, the suspension rule is in a child.
    query = "does time waiting on the requester count toward the response target"
    result = retriever.retrieve(query, scope)
    recorder.log_retrieval(result, top_k=settings.top_k)

    print(f"Query: {query!r}")
    print(f"Status: {result.status} via {result.retrieval_path}, "
          f"{len(result.chunks)} chunk(s), ~{result.token_estimate} tokens")
    print(f"Threshold in force: {result.threshold:.2f} "
          f"(from the {result.retrieval_path} backend), "
          f"best match {result.max_similarity:.2f}")
    print()
    print(assemble_context(result))

    banner("Retrieval: a query the corpus does not cover")
    miss = retriever.retrieve(OUT_OF_SCOPE_QUERIES[0], scope)
    print(f"Query: {OUT_OF_SCOPE_QUERIES[0]!r}")
    print()
    print(assemble_context(miss))

    # -- evaluation --------------------------------------------------------
    banner("Evaluation")
    evaluation = evaluate(
        retriever,
        scope,
        golden=GOLDEN_QUERIES,
        out_of_scope=OUT_OF_SCOPE_QUERIES,
    )
    print(evaluation.summary())

    # -- telemetry ---------------------------------------------------------
    banner("Run telemetry")
    recorder.flush()
    processing = sink.rows(RunRecorder.PROCESSING_TABLE)
    retrieval = sink.rows(RunRecorder.RETRIEVAL_TABLE)
    print(f"{len(processing)} processing log record(s), {len(retrieval)} retrieval record(s)")
    for row in processing:
        if row["level"] in ("WARN", "ERROR"):
            print(f"  [{row['level']}] {row['stage']}: {row['message']}")

    banner("Done")
    print(
        "Every stage above ran real pipeline code. The only substitutions were "
        "the in-process\nindex and the passthrough model client — both implement "
        "the same protocols as the\nDatabricks adapters in structured_kb.indexing "
        "and structured_kb.enrichment.llm."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
