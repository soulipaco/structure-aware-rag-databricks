"""Run the local retrieval pipeline on the acquired public eCFR corpus."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from structured_kb import RetrievalScope, Retriever, Settings, pipeline
from structured_kb.indexing import InMemoryTableStore, LocalVectorIndex
from structured_kb.public_evaluation import evaluate_public, print_metrics

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "data" / "raw" / "ecfr"
DEFAULT_GOLD = ROOT / "data" / "evaluation" / "ecfr_gold.json"
EXPECTED_PARTS = frozenset({"11", "210", "211"})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    data_root = args.data_root.resolve()
    files = sorted(data_root.glob("*.xml")) if data_root.is_dir() else []
    if len(files) != 3:
        print(
            "Expected three acquired eCFR XML files. Run "
            "`python scripts/acquire_ecfr_demo.py` first.",
            file=sys.stderr,
        )
        return 1

    temporary = args.workdir is None
    workdir = args.workdir or Path(tempfile.mkdtemp(prefix="structured_kb_ecfr_"))
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        return run(data_root, workdir, args.gold)
    finally:
        if temporary and not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)
        elif args.keep or args.workdir:
            print(f"\nOutput kept at: {workdir}")


def run(data_root: Path, workdir: Path, gold_path: Path = DEFAULT_GOLD) -> int:
    settings = Settings(
        landing_root=data_root.as_posix(),
        extracted_root=(workdir / "extracted").as_posix(),
        kb_root=(workdir / "knowledge_base").as_posix(),
        state_root=(workdir / "state").as_posix(),
        project_id="ecfr_demo",
        collection_id="title21_2026_07_31",
        llm_enabled=False,
    )
    store = InMemoryTableStore()
    index = LocalVectorIndex(settings.index_name)
    report = pipeline.run(
        settings,
        store=store,
        index=index,
        guidance="Public, point-in-time eCFR demonstration corpus.",
    )
    print(report.summary())
    print(
        "\nNote: the reference count above is the legacy document-title matcher. "
        "The CFR edge line is the governed relation set persisted separately "
        "and used by the exact one-hop retrieval path."
    )

    parts = {str(item.metadata.get("part_number", "")) for item in report.extractions}
    if report.failures or parts != EXPECTED_PARTS:
        print(f"Unexpected corpus result: parts={sorted(parts)}, failures={report.failures}")
        return 1

    print("\nRecovered public structure")
    for result in report.extractions:
        print(
            f"  21 CFR Part {result.metadata['part_number']}: "
            f"{len(result.sections)} sections, confidence {result.confidence:.1f}"
        )

    retriever = Retriever(
        index=index,
        settings=settings,
        rows=store.read(settings.table(pipeline.CHUNKS_TABLE)),
        relation_rows=store.read(settings.table(pipeline.RELATIONS_TABLE)),
    )
    scope = RetrievalScope(
        project_id=settings.project_id,
        collection_id=settings.collection_id,
    )

    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    print("\nPublic retrieval evaluation")
    baseline = evaluate_public(retriever, scope, gold, expand_relations=False)
    related = evaluate_public(retriever, scope, gold, expand_relations=True)
    print_metrics("vector + hierarchy baseline", baseline)
    print_metrics("baseline + exact one-hop CFR edges", related)

    print("\nOne-hop trace: imported Part 211 definitions")
    trace = retriever.retrieve(
        "Which definitions apply to Part 211, and where are they defined?",
        scope,
        expand_relations=True,
    )
    for chunk in trace.chunks:
        print(f"  [{chunk.retrieval_path:<8}] {chunk.heading_path}")

    if related["question_passes"] != related["question_count"]:
        print("Relationship-aware evaluation contains misses; inspect per-query output.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
