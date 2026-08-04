"""Reviewed eCFR evaluation shared by local and Databricks demo runners."""

from __future__ import annotations

from .relations import detect_cfr_citations
from .retrieval import RetrievalScope, Retriever


def evaluate_public(
    retriever: Retriever,
    scope: RetrievalScope,
    gold: dict[str, object],
    *,
    expand_relations: bool,
) -> dict[str, int]:
    """Score citation, evidence, question, and abstention outcomes."""
    in_scope = gold.get("in_scope", [])
    out_of_scope = gold.get("out_of_scope", [])
    if not isinstance(in_scope, list) or not isinstance(out_of_scope, list):
        raise ValueError("gold file must contain in_scope and out_of_scope lists")

    expected_total = 0
    found_total = 0
    evidence_total = 0
    evidence_found = 0
    passes = 0

    for record in in_scope:
        if not isinstance(record, dict):
            raise ValueError("gold in_scope records must be objects")
        result = retriever.retrieve(
            str(record["query"]), scope, expand_relations=expand_relations
        )
        expected = {str(value) for value in record.get("expected_citations", [])}
        found = {
            citation.canonical
            for chunk in result.chunks
            for citation in detect_cfr_citations(chunk.heading_path)
        }
        fragments = [str(value).lower() for value in record.get("expected_evidence", [])]
        evidence = " ".join(
            f"{chunk.heading_path} {chunk.evidence_text} {chunk.expanded_context}"
            for chunk in result.chunks
        ).lower()
        citation_ok = expected <= found
        evidence_ok = all(fragment in evidence for fragment in fragments)
        passes += int(result.used and citation_ok and evidence_ok)
        expected_total += len(expected)
        found_total += len(expected & found)
        evidence_total += len(fragments)
        evidence_found += sum(fragment in evidence for fragment in fragments)

    abstentions = 0
    for record in out_of_scope:
        if not isinstance(record, dict):
            raise ValueError("gold out_of_scope records must be objects")
        result = retriever.retrieve(
            str(record["query"]), scope, expand_relations=expand_relations
        )
        abstentions += int(result.status == str(record.get("expected_status")))

    return {
        "question_passes": passes,
        "question_count": len(in_scope),
        "citations_found": found_total,
        "citations_expected": expected_total,
        "evidence_found": evidence_found,
        "evidence_expected": evidence_total,
        "abstentions": abstentions,
        "out_of_scope_count": len(out_of_scope),
    }


def print_metrics(label: str, metrics: dict[str, int]) -> None:
    """Print a compact portfolio-friendly metric block."""
    print(f"\n  {label}")
    print(f"    question pass   {metrics['question_passes']}/{metrics['question_count']}")
    print(f"    citation recall {metrics['citations_found']}/{metrics['citations_expected']}")
    print(f"    evidence recall {metrics['evidence_found']}/{metrics['evidence_expected']}")
    print(f"    abstention      {metrics['abstentions']}/{metrics['out_of_scope_count']}")
