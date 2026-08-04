from __future__ import annotations

from typing import Any

import pytest

from structured_kb.contracts import (
    Derivation,
    Groundedness,
    RetrievalResult,
    RetrievedChunk,
)
from structured_kb.indexing import DatabricksVectorIndex
from structured_kb.public_evaluation import evaluate_public, print_metrics
from structured_kb.retrieval import RetrievalScope


class FakeRetriever:
    def retrieve(
        self, query: str, scope: RetrievalScope, *, expand_relations: bool
    ) -> RetrievalResult:
        del scope, expand_relations
        if query == "covered":
            chunk = RetrievedChunk(
                chunk_id="chunk-1",
                document_id="document-1",
                relative_path="part-211.md",
                heading_path="§ 211.3",
                evidence_text="Definitions set forth in 21 CFR 210.3 apply.",
                similarity=0.9,
                derivation=Derivation.OBSERVED,
                groundedness=Groundedness.GROUNDED,
            )
            return RetrievalResult(query=query, status="found", chunks=[chunk])
        return RetrievalResult(query=query, status="not_found")


def test_public_evaluation_scores_citations_evidence_and_abstention(capsys: Any) -> None:
    gold: dict[str, object] = {
        "in_scope": [
            {
                "query": "covered",
                "expected_citations": ["21 CFR 211.3"],
                "expected_evidence": ["definitions set forth"],
            }
        ],
        "out_of_scope": [{"query": "missing", "expected_status": "not_found"}],
    }

    metrics = evaluate_public(
        FakeRetriever(),  # type: ignore[arg-type]
        RetrievalScope("project", "collection"),
        gold,
        expand_relations=True,
    )

    assert metrics == {
        "question_passes": 1,
        "question_count": 1,
        "citations_found": 1,
        "citations_expected": 1,
        "evidence_found": 1,
        "evidence_expected": 1,
        "abstentions": 1,
        "out_of_scope_count": 1,
    }
    print_metrics("reviewed", metrics)
    assert "question pass   1/1" in capsys.readouterr().out


@pytest.mark.parametrize(
    "gold, message",
    [
        ({"in_scope": {}, "out_of_scope": []}, "in_scope and out_of_scope lists"),
        ({"in_scope": ["bad"], "out_of_scope": []}, "in_scope records"),
        ({"in_scope": [], "out_of_scope": ["bad"]}, "out_of_scope records"),
    ],
)
def test_public_evaluation_rejects_malformed_gold(
    gold: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        evaluate_public(
            FakeRetriever(),  # type: ignore[arg-type]
            RetrievalScope("project", "collection"),
            gold,
            expand_relations=False,
        )


def test_vector_index_waits_for_triggered_update() -> None:
    calls: list[dict[str, object]] = []

    class ReadyIndex:
        def wait_until_ready(self, **kwargs: object) -> None:
            calls.append(kwargs)

    index = DatabricksVectorIndex(
        "catalog.schema.index",
        endpoint="vector-endpoint",
        source_table="catalog.schema.chunks",
        embedding_endpoint="embedding-endpoint",
    )
    index._index = ReadyIndex()

    index.wait_until_ready(timeout_seconds=12)

    assert calls[0]["wait_for_updates"] is True
    assert calls[0]["timeout"].total_seconds() == 12  # type: ignore[union-attr]


def test_vector_index_wait_fails_when_index_is_unavailable() -> None:
    index = DatabricksVectorIndex(
        "catalog.schema.index",
        endpoint="vector-endpoint",
        source_table="catalog.schema.chunks",
        embedding_endpoint="embedding-endpoint",
    )
    index._connect = lambda: None  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="unavailable"):
        index.wait_until_ready()


def test_vector_index_reads_score_declared_in_response_manifest() -> None:
    class SearchIndex:
        def similarity_search(self, **kwargs: object) -> dict[str, object]:
            del kwargs
            return {
                "manifest": {
                    "columns": [{"name": "chunk_id"}, {"name": "score"}]
                },
                "result": {"data_array": [["chunk-1", 0.6984]]},
            }

    index = DatabricksVectorIndex(
        "catalog.schema.index",
        endpoint="vector-endpoint",
        source_table="catalog.schema.chunks",
        embedding_endpoint="embedding-endpoint",
    )
    index._index = SearchIndex()

    hits = index.search("closed systems", top_k=3)

    assert hits[0].score == pytest.approx(0.6984)
    assert hits[0].row == {"chunk_id": "chunk-1"}
