"""Evaluate the deployed public eCFR tables and live Vector Search index."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from structured_kb import RetrievalScope, Retriever, Settings
from structured_kb.indexing import DatabricksVectorIndex
from structured_kb.public_evaluation import evaluate_public, print_metrics
from structured_kb.relations import detect_cfr_citations

ROOT = (
    Path(__file__).resolve().parents[1]
    if "__file__" in globals()
    else Path.cwd()
)
DEFAULT_GOLD = ROOT / "data" / "evaluation" / "ecfr_gold.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--collection-id", required=True)
    parser.add_argument("--embedding-endpoint", required=True)
    parser.add_argument("--vector-endpoint", required=True)
    parser.add_argument("--similarity-threshold", type=float, default=0.66)
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    args = parser.parse_args()

    from pyspark.sql import SparkSession, functions as F

    spark = SparkSession.builder.getOrCreate()
    settings = Settings(
        catalog=args.catalog,
        schema=args.schema,
        project_id=args.project_id,
        collection_id=args.collection_id,
        embedding_endpoint=args.embedding_endpoint,
        vector_endpoint=args.vector_endpoint,
        similarity_threshold=args.similarity_threshold,
    )
    problems = settings.validate()
    if problems:
        raise ValueError("Invalid settings: " + "; ".join(problems))

    filters = (F.col("project_id") == args.project_id) & (
        F.col("collection_id") == args.collection_id
    )
    chunk_table = settings.table("knowledge_chunks")
    relation_table = settings.table("relation_edges")
    rows = [row.asDict(recursive=True) for row in spark.table(chunk_table).where(filters).collect()]
    relation_rows = [
        row.asDict(recursive=True)
        for row in spark.table(relation_table).where(filters).collect()
    ]
    if not rows or not relation_rows:
        raise RuntimeError("Evaluation requires populated chunk and relation tables")

    index = DatabricksVectorIndex(
        settings.index_name,
        endpoint=settings.vector_endpoint,
        source_table=chunk_table,
        embedding_endpoint=settings.embedding_endpoint,
    )
    index.wait_until_ready(timeout_seconds=900)

    retriever = Retriever(
        index=index,
        settings=settings,
        rows=rows,
        relation_rows=relation_rows,
    )
    scope = RetrievalScope(project_id=args.project_id, collection_id=args.collection_id)
    gold = json.loads(args.gold.read_text(encoding="utf-8"))

    baseline = evaluate_public(retriever, scope, gold, expand_relations=False)
    related = evaluate_public(retriever, scope, gold, expand_relations=True)
    print_metrics("Vector Search + hierarchy baseline", baseline)
    print_metrics("Vector Search + persisted exact CFR edges", related)

    expected = (
        related["question_passes"] == related["question_count"]
        and related["citations_found"] == related["citations_expected"]
        and related["evidence_found"] == related["evidence_expected"]
        and related["abstentions"] == related["out_of_scope_count"]
    )
    if not expected:
        print("\nPer-query diagnostics at score floor 0.0")
        for group in (gold.get("in_scope", []), gold.get("out_of_scope", [])):
            for record in group:
                result = retriever.retrieve(
                    str(record["query"]),
                    scope,
                    similarity_threshold=0.0,
                    expand_relations=True,
                )
                citations = sorted(
                    {
                        citation.canonical
                        for chunk in result.chunks
                        for citation in detect_cfr_citations(chunk.heading_path)
                    }
                )
                print(
                    f"  {record.get('id', '<unknown>')}: status={result.status}, "
                    f"max_score={result.max_similarity:.4f}, path={result.retrieval_path}, "
                    f"citations={citations}"
                )
                for chunk in result.chunks:
                    print(
                        f"    [{chunk.retrieval_path}] {chunk.similarity:.4f} "
                        f"{chunk.heading_path}"
                    )
        raise RuntimeError("Live relationship-aware evaluation missed reviewed gold evidence")
    print("\nLive public evaluation passed all reviewed checks.")
    return 0


if __name__ == "__main__":
    exit_code = main()
    if exit_code:
        raise SystemExit(exit_code)
