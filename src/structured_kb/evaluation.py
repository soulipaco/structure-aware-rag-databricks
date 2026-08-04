"""Retrieval evaluation.

Measures the things that actually go wrong in a document-retrieval system, which
are not the things a single accuracy number captures.

Four metrics, each tied to a distinct failure:

``hit_rate``
    Did the right document appear at all? Low hit rate is a chunking or indexing
    problem.
``mrr``
    How highly was it ranked? Good hit rate with poor MRR is a ranking problem —
    the answer is there but the budget cuts it off.
``evidence_rate``
    Did the expected text actually appear in retrieved evidence? A hit on the
    right document whose retrieved chunk lacks the answer is still a miss, and
    hit rate alone scores it as success.
``abstention_rate``
    On queries the corpus does not cover, did the system correctly return
    nothing? A system that always retrieves something scores well on the first
    three metrics and is dangerous, because every out-of-scope question gets
    confident, irrelevant context.

The last one is why abstention is a first-class metric here rather than an
afterthought. Optimising recall alone reliably produces a system that never says
"I don't know".
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from .contracts import Derivation, RetrievalResult
from .retrieval import RetrievalScope, Retriever

LOGGER = logging.getLogger(__name__)


@dataclass
class QueryOutcome:
    """Result of evaluating one query."""

    query: str
    status: str
    expected_document: str | None = None
    expected_text: str | None = None
    hit_rank: int | None = None
    evidence_found: bool = False
    max_similarity: float = 0.0
    retrieval_path: str = ""
    context_tokens: int = 0
    quotable_chunks: int = 0
    generated_chunks: int = 0

    @property
    def hit(self) -> bool:
        return self.hit_rank is not None

    @property
    def reciprocal_rank(self) -> float:
        return 1.0 / self.hit_rank if self.hit_rank else 0.0


@dataclass
class EvaluationReport:
    """Aggregate metrics over an evaluation set."""

    in_scope: list[QueryOutcome] = field(default_factory=list)
    out_of_scope: list[QueryOutcome] = field(default_factory=list)

    @property
    def hit_rate(self) -> float:
        return _mean([1.0 if o.hit else 0.0 for o in self.in_scope])

    @property
    def mrr(self) -> float:
        return _mean([o.reciprocal_rank for o in self.in_scope])

    @property
    def evidence_rate(self) -> float:
        return _mean([1.0 if o.evidence_found else 0.0 for o in self.in_scope])

    @property
    def abstention_rate(self) -> float:
        """Share of out-of-scope queries that correctly returned nothing."""
        return _mean([1.0 if o.status != "found" else 0.0 for o in self.out_of_scope])

    @property
    def mean_context_tokens(self) -> float:
        return _mean([float(o.context_tokens) for o in self.in_scope])

    @property
    def quotable_share(self) -> float:
        """Share of retrieved chunks whose text may be quoted as evidence.

        A low value is not necessarily a fault — it means enrichment rewrote
        most chunks, so answers must paraphrase rather than quote. It is
        reported because a reader should know which mode the system is in.
        """
        quotable = sum(o.quotable_chunks for o in self.in_scope)
        total = quotable + sum(o.generated_chunks for o in self.in_scope)
        return quotable / total if total else 0.0

    def misses(self) -> list[QueryOutcome]:
        return [o for o in self.in_scope if not o.hit or not o.evidence_found]

    def false_answers(self) -> list[QueryOutcome]:
        """Out-of-scope queries the system answered anyway."""
        return [o for o in self.out_of_scope if o.status == "found"]

    def summary(self) -> str:
        lines = [
            f"Evaluated {len(self.in_scope)} in-scope and "
            f"{len(self.out_of_scope)} out-of-scope query/queries",
            "",
            f"  hit rate         {self.hit_rate:6.1%}   right document retrieved",
            f"  MRR              {self.mrr:6.3f}   rank of the right document",
            f"  evidence rate    {self.evidence_rate:6.1%}   expected text present in evidence",
            f"  abstention rate  {self.abstention_rate:6.1%}   correctly returned nothing",
            f"  quotable share   {self.quotable_share:6.1%}   chunks citable as source evidence",
            f"  mean context     {self.mean_context_tokens:6.0f}   tokens per answered query",
        ]

        misses = self.misses()
        if misses:
            lines.extend(["", f"Misses ({len(misses)}):"])
            for outcome in misses:
                detail = (
                    "document not retrieved" if not outcome.hit
                    else f"retrieved at rank {outcome.hit_rank} but expected text absent"
                )
                lines.append(f"  {outcome.query!r}: {detail}")

        false_answers = self.false_answers()
        if false_answers:
            lines.extend(["", f"Answered out-of-scope queries ({len(false_answers)}):"])
            for outcome in false_answers:
                lines.append(f"  {outcome.query!r} (similarity {outcome.max_similarity:.2f})")

        return "\n".join(lines)


def evaluate(
    retriever: Retriever,
    scope: RetrievalScope,
    *,
    golden: Sequence[Mapping[str, object]],
    out_of_scope: Sequence[str] = (),
    top_k: int | None = None,
) -> EvaluationReport:
    """Run an evaluation set through a retriever.

    Args:
        retriever: Configured retriever.
        scope: Isolation scope for every query.
        golden: Records with ``query``, ``expect_document``, and optionally
            ``expect_text``.
        out_of_scope: Queries the corpus should not answer.
        top_k: Override the retriever's default.
    """
    report = EvaluationReport()

    for record in golden:
        query = str(record["query"])
        result = retriever.retrieve(query, scope, top_k=top_k)
        report.in_scope.append(
            _outcome(
                query,
                result,
                expected_document=str(record.get("expect_document") or "") or None,
                expected_text=str(record.get("expect_text") or "") or None,
            )
        )

    for query in out_of_scope:
        result = retriever.retrieve(query, scope, top_k=top_k)
        report.out_of_scope.append(_outcome(query, result))

    LOGGER.info(
        "Evaluation: hit_rate=%.1f%% mrr=%.3f evidence_rate=%.1f%% abstention=%.1f%%",
        report.hit_rate * 100, report.mrr, report.evidence_rate * 100,
        report.abstention_rate * 100,
    )
    return report


def _outcome(
    query: str,
    result: RetrievalResult,
    *,
    expected_document: str | None = None,
    expected_text: str | None = None,
) -> QueryOutcome:
    outcome = QueryOutcome(
        query=query,
        status=result.status,
        expected_document=expected_document,
        expected_text=expected_text,
        max_similarity=result.max_similarity,
        retrieval_path=result.retrieval_path,
        context_tokens=result.token_estimate,
        quotable_chunks=sum(1 for c in result.chunks if c.is_quotable),
        generated_chunks=sum(
            1 for c in result.chunks if c.derivation is Derivation.LLM_GENERATED
        ),
    )

    if expected_document:
        for rank, chunk in enumerate(result.chunks, 1):
            if chunk.relative_path == expected_document:
                outcome.hit_rank = rank
                break

    if expected_text:
        needle = expected_text.lower()
        # Expanded context counts: it is shown to the model, and the whole point
        # of hierarchical expansion is that the answer is sometimes there.
        outcome.evidence_found = any(
            needle in f"{c.evidence_text} {c.expanded_context}".lower()
            for c in result.chunks
        )

    return outcome


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0
