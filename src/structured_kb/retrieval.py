"""Stage 8 — retrieval and context assembly.

Two retrieval mechanisms, doing different jobs:

**Semantic search** finds candidates. Given a question, it returns chunks whose
embedded text is semantically close. It is good at "which part of the corpus is
about this" and indifferent to document structure.

**Hierarchical expansion** repairs context. A semantic hit is a leaf, and a leaf
often does not contain the qualifier that makes it correct: the exception is in
the parent section, the threshold table is a sibling. Expansion walks the section
tree the chunker recorded — see :class:`structured_kb.chunking.SectionTree` — and
attaches the parent and, when budget allows, siblings.

These are complementary, not alternatives. Search without expansion returns
technically-relevant fragments that are missing their conditions. Expansion
without search has nowhere to start.

A keyword path exists as a fallback for when no index is configured or a search
call fails. It is not a "hybrid ranker" — it is a degradation path, and the
result records which path served it so a monitoring dashboard can show how often
the system is running degraded.

Everything is budgeted. A retrieval that returns 12k tokens of context has not
answered anything; it has moved the problem into the model's context window.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .config import CHARS_PER_TOKEN, Settings
from .contracts import Derivation, Groundedness, RetrievalResult, RetrievedChunk
from .indexing import SearchHit, VectorIndex
from .relations import detect_cfr_citations

LOGGER = logging.getLogger(__name__)

#: Share of the token budget expansion may consume. The primary hits must keep
#: the majority: expansion adds context, it does not replace the answer.
EXPANSION_BUDGET_SHARE = 0.35

#: Threshold for the keyword fallback, whose score is the share of query terms
#: present in a chunk. Roughly a third of the terms must appear — enough to
#: exclude incidental single-word matches without demanding an exact phrase.
KEYWORD_THRESHOLD = 0.34

#: Used only when there is no index to ask and no configured override.
FALLBACK_THRESHOLD = 0.5

_WORD = re.compile(r"[a-z0-9]{3,}")

_STOPWORDS = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "what", "when", "how",
    "was", "were", "have", "has", "been", "should", "would", "could", "does",
    "did", "which", "whether", "are", "any", "all", "can", "may", "must",
    "about", "into", "than", "then", "there", "these", "those", "will",
})


@dataclass
class RetrievalScope:
    """Isolation boundary for a query.

    Applied as index filters rather than as post-filtering, so a chunk outside
    the scope is never scored, never ranked, and cannot leak through a paging
    bug. Cross-collection leakage becomes structurally impossible rather than
    something a reviewer has to verify.
    """

    project_id: str
    collection_id: str
    category: str | None = None

    def as_filters(self) -> dict[str, Any]:
        filters: dict[str, Any] = {
            "project_id": self.project_id,
            "collection_id": self.collection_id,
            # Redundant with the index sync, which already excludes these.
            # Stated anyway: a stale index that still contains them must not be
            # able to serve them.
            "indexable": True,
        }
        if self.category:
            filters["category"] = self.category
        return filters


class Retriever:
    """Retrieves and assembles context for a query."""

    def __init__(
        self,
        *,
        index: VectorIndex | None = None,
        settings: Settings | None = None,
        rows: Sequence[Mapping[str, Any]] | None = None,
        relation_rows: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        """
        Args:
            index: Search index. When None, only the keyword path is available.
            settings: Thresholds and budgets.
            rows: Table rows backing the keyword fallback and hierarchical
                expansion. Expansion needs sibling and parent chunks that the
                search results themselves do not contain.
            relation_rows: Persisted, scoped relation-edge rows. When absent,
                exact CFR edges are reconstructed from the supplied chunks.
        """
        self.index = index
        self.settings = settings or Settings()
        self._rows: list[dict[str, Any]] = [dict(r) for r in (rows or [])]
        self._relation_rows: list[dict[str, Any]] = [
            dict(r) for r in (relation_rows or [])
        ]
        self._by_chunk_id: dict[str, dict[str, Any]] = {
            str(row.get("chunk_id", "")): row for row in self._rows
        }
        self._edges_by_source: dict[str, list[dict[str, Any]]] = {}
        for edge in self._relation_rows:
            if edge.get("resolution_status") == "resolved":
                self._edges_by_source.setdefault(
                    str(edge.get("source_node_id", "")), []
                ).append(edge)
        self._by_heading: dict[str, list[dict[str, Any]]] = {}
        self._by_cfr_citation: dict[str, list[dict[str, Any]]] = {}
        for row in self._rows:
            heading = str(row.get("heading_path", ""))
            self._by_heading.setdefault(heading, []).append(row)
            for citation in detect_cfr_citations(heading):
                self._by_cfr_citation.setdefault(citation.canonical, []).append(row)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def retrieve(
        self,
        query: str,
        scope: RetrievalScope,
        *,
        top_k: int | None = None,
        similarity_threshold: float | None = None,
        max_context_tokens: int | None = None,
        expand: bool | None = None,
        expand_relations: bool = False,
    ) -> RetrievalResult:
        """Retrieve context for one query. Never raises."""
        top_k = top_k or self.settings.top_k
        budget = max_context_tokens or self.settings.max_context_tokens
        expand = self.settings.expand_hierarchy if expand is None else expand

        if not query.strip():
            return RetrievalResult(query=query, status="not_found", retrieval_path="none")

        try:
            hits, path = self._search(query, scope, top_k)
        except Exception as exc:
            LOGGER.exception("Retrieval failed for query=%r", query)
            return RetrievalResult(query=query, status="error", error=str(exc))

        if not hits and self.index is None and not self._rows:
            return RetrievalResult(query=query, status="skipped", retrieval_path="none")

        # Resolved after the path is known, because the two paths score on
        # different scales and a single threshold cannot be right for both.
        threshold = self._threshold(path, similarity_threshold)

        candidates = [_to_chunk(hit, path) for hit in hits if hit.score >= threshold]
        if not candidates:
            return RetrievalResult(
                query=query,
                status="not_found",
                retrieval_path=path,
                threshold=threshold,
                max_similarity=max((h.score for h in hits), default=0.0),
            )

        selected = _within_budget(candidates, budget)

        relation_count = 0
        if expand_relations:
            relation_count = self._expand_relations(selected, scope, budget)

        if expand:
            self._expand(selected, budget)

        return RetrievalResult(
            query=query,
            status="found",
            chunks=selected,
            retrieval_path=f"{path}+relation" if relation_count else path,
            threshold=threshold,
            max_similarity=max(c.similarity for c in selected),
            token_estimate=_tokens_of(selected),
        )

    def _expand_relations(
        self,
        chunks: list[RetrievedChunk],
        scope: RetrievalScope,
        budget: int,
    ) -> int:
        """Append exact, in-scope CFR targets as separately citable evidence."""
        if not self._by_cfr_citation:
            return 0

        seeds = list(chunks)
        existing = {chunk.chunk_id for chunk in chunks}
        filters = scope.as_filters()
        used = _tokens_of(chunks)
        added = 0

        for seed in seeds:
            target_rows: list[dict[str, Any]] = []
            if self._relation_rows:
                for edge in self._edges_by_source.get(seed.chunk_id, []):
                    if (
                        edge.get("project_id") != scope.project_id
                        or edge.get("collection_id") != scope.collection_id
                    ):
                        continue
                    target_row = self._by_chunk_id.get(
                        str(edge.get("target_node_id", ""))
                    )
                    if target_row is not None:
                        target_rows.append(target_row)
            else:
                for citation in detect_cfr_citations(seed.evidence_text):
                    target_rows.extend(
                        self._by_cfr_citation.get(citation.canonical, [])
                    )

            for row in target_rows:
                chunk_id = str(row.get("chunk_id", ""))
                if chunk_id in existing or not _matches(row, filters):
                    continue
                target_chunk = _to_chunk(
                    SearchHit(row=dict(row), score=seed.similarity), "relation"
                )
                cost = max(1, len(target_chunk.evidence_text) // CHARS_PER_TOKEN)
                if used + cost > budget:
                    continue
                chunks.append(target_chunk)
                existing.add(chunk_id)
                used += cost
                added += 1
        return added

    def _threshold(self, path: str, override: float | None) -> float:
        """Resolve the score floor for the path that served this query.

        Precedence: explicit argument, then configured override, then the
        backend's own calibration.
        """
        if override is not None:
            return override
        if self.settings.similarity_threshold is not None:
            return self.settings.similarity_threshold
        if path == "keyword":
            return KEYWORD_THRESHOLD
        if self.index is not None:
            return self.index.default_threshold
        return FALLBACK_THRESHOLD

    # ------------------------------------------------------------------
    # Search paths
    # ------------------------------------------------------------------

    def _search(
        self, query: str, scope: RetrievalScope, top_k: int
    ) -> tuple[list[SearchHit], str]:
        """Try semantic search; fall back to keyword matching."""
        filters = scope.as_filters()

        if self.index is not None and self.index.exists:
            hits = self.index.search(query, top_k=top_k, filters=filters)
            if hits:
                return hits, "vector"
            # An empty result from a live index is a real answer, not a failure:
            # falling back to keyword matching here would manufacture weak hits
            # for a query the corpus genuinely does not cover.
            return [], "vector"

        LOGGER.debug("No usable index — using keyword fallback")
        return self._keyword_search(query, filters, top_k), "keyword"

    def _keyword_search(
        self, query: str, filters: Mapping[str, Any], top_k: int
    ) -> list[SearchHit]:
        """Term-overlap match over table rows.

        Scores by the share of query terms present, so the returned value is on
        the same 0-1 scale as a similarity score and the caller's threshold
        keeps its meaning across both paths.
        """
        terms = _terms(query)
        if not terms or not self._rows:
            return []

        hits: list[SearchHit] = []
        for row in self._rows:
            if not _matches(row, filters):
                continue
            haystack = f"{row.get('retrieval_text', '')} {row.get('title', '')}".lower()
            matched = sum(1 for term in terms if term in haystack)
            if matched:
                hits.append(SearchHit(row=dict(row), score=matched / len(terms)))

        hits.sort(key=lambda h: (-h.score, str(h.row.get("chunk_id", ""))))
        return hits[:top_k]

    # ------------------------------------------------------------------
    # Hierarchical expansion
    # ------------------------------------------------------------------

    def _expand(self, chunks: Sequence[RetrievedChunk], budget: int) -> None:
        """Attach parent and sibling context to each hit, within budget.

        Mutates ``expanded_context`` in place. Expansion never adds a new
        citation: the attached text is context for reading the hit, and only the
        hit itself is cited. Presenting expanded text as a separate source would
        imply the search found it, which it did not.
        """
        if not self._rows:
            return

        allowance = int(budget * EXPANSION_BUDGET_SHARE)
        used = _tokens_of(chunks)
        already = {c.chunk_id for c in chunks}

        for chunk in chunks:
            if used >= budget:
                break

            for row in self._context_rows(chunk, already):
                text = str(row.get("evidence_text", "")).strip()
                if not text:
                    continue

                cost = max(1, len(text) // CHARS_PER_TOKEN)
                if cost > allowance or used + cost > budget:
                    continue

                heading = str(row.get("heading_path", "")) or "(document root)"
                addition = f"[{heading}]\n{text}"
                chunk.expanded_context = (
                    f"{chunk.expanded_context}\n\n{addition}".strip()
                    if chunk.expanded_context
                    else addition
                )
                already.add(str(row.get("chunk_id", "")))
                used += cost
                allowance -= cost

    def _context_rows(
        self, chunk: RetrievedChunk, exclude: set[str]
    ) -> list[dict[str, Any]]:
        """Parent rows first, then siblings — nearest useful context first."""
        heading = chunk.heading_path
        if not heading:
            return []

        out: list[dict[str, Any]] = []

        parent = heading.rsplit(" > ", 1)[0] if " > " in heading else None
        if parent:
            out.extend(self._by_heading.get(parent, []))

            prefix = f"{parent} > "
            for path, rows in self._by_heading.items():
                if path != heading and path.startswith(prefix):
                    out.extend(rows)

        return [
            row for row in out
            if str(row.get("chunk_id", "")) not in exclude
            and str(row.get("document_id", "")) == chunk.document_id
        ]


# ---------------------------------------------------------------------------
# Context assembly
# ---------------------------------------------------------------------------


def assemble_context(result: RetrievalResult, *, label: str = "Retrieved context") -> str:
    """Render retrieved context for a downstream model prompt.

    The rendering is where the provenance model pays off. Each source is
    labelled with its derivation and groundedness, and text that is not
    source-observed is explicitly marked as not quotable. A downstream model is
    told, in the prompt, which text it may attribute to the corpus and which it
    may only use to orient itself.

    A miss renders an explicit reason rather than an empty block. Silence reads
    as "nothing relevant exists", which invites the model to answer from its own
    priors; a stated reason does not.
    """
    lines = [f"### {label}"]

    if not result.used:
        lines.append("Status: no_relevant_context_found")
        if result.missing_reason:
            lines.append(f"Reason: {result.missing_reason}")
        lines.append(
            "Do not answer from prior knowledge. State that the knowledge base "
            "does not cover this."
        )
        return "\n".join(lines)

    lines.append(f"Status: relevant_context_found (via {result.retrieval_path} search)")
    if result.low_confidence:
        lines.append(
            f"Caution: best match scored {result.max_similarity:.2f}, below the "
            "confidence threshold. Treat as weak evidence."
        )

    for position, chunk in enumerate(result.chunks, 1):
        lines.extend([
            "",
            f"Source {position}:",
            f"  document: {chunk.relative_path}",
            f"  section: {chunk.heading_path or '(document root)'}",
            f"  chunk_id: {chunk.chunk_id}",
            f"  similarity: {chunk.similarity:.2f}",
            f"  derivation: {chunk.derivation.value}",
            f"  groundedness: {chunk.groundedness.value}",
            f"  quotable: {'yes' if chunk.is_quotable else 'no — paraphrase only'}",
            "  content:",
            _indent(chunk.evidence_text),
        ])
        if chunk.expanded_context:
            lines.extend([
                "  surrounding context (for interpretation; cite the source above, not this):",
                _indent(chunk.expanded_context),
            ])

    lines.extend([
        "",
        "Answer only from the sources above. Cite the chunk_id of each source you "
        "use. If they do not contain the answer, say so.",
    ])
    return "\n".join(lines)


def _indent(text: str, prefix: str = "    ") -> str:
    return "\n".join(f"{prefix}{line}" for line in text.strip().splitlines())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_chunk(hit: SearchHit, path: str) -> RetrievedChunk:
    row = hit.row
    source_ref = row.get("source_ref_json") or "{}"
    relative_path = str(row.get("document_id", ""))

    if isinstance(source_ref, str):
        import json
        try:
            parsed = json.loads(source_ref)
            relative_path = str(parsed.get("document", relative_path))
        except (ValueError, TypeError):
            pass
    elif isinstance(source_ref, dict):
        relative_path = str(source_ref.get("document", relative_path))

    return RetrievedChunk(
        chunk_id=str(row.get("chunk_id", "")),
        document_id=str(row.get("document_id", "")),
        relative_path=relative_path,
        heading_path=str(row.get("heading_path", "")),
        evidence_text=str(row.get("evidence_text", "")),
        similarity=hit.score,
        derivation=_as_derivation(row.get("derivation")),
        groundedness=_as_groundedness(row.get("groundedness")),
        retrieval_path=path,
    )


def _within_budget(chunks: Sequence[RetrievedChunk], budget: int) -> list[RetrievedChunk]:
    """Take chunks in rank order until the budget is spent.

    Stops rather than skipping ahead to smaller chunks: reordering by size would
    quietly promote a weak short chunk over a strong long one and make relevance
    a function of length.
    """
    selected: list[RetrievedChunk] = []
    used = 0
    for chunk in chunks:
        cost = max(1, len(chunk.evidence_text) // CHARS_PER_TOKEN)
        if used + cost > budget:
            break
        selected.append(chunk)
        used += cost
    # Always return the top hit, even if it alone exceeds the budget — an empty
    # result would misreport "nothing found" for a query that did match.
    return selected or list(chunks[:1])


def _tokens_of(chunks: Sequence[RetrievedChunk]) -> int:
    return sum(
        max(1, (len(c.evidence_text) + len(c.expanded_context)) // CHARS_PER_TOKEN)
        for c in chunks
    )


def _terms(query: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for word in _WORD.findall(query.lower()):
        if word not in _STOPWORDS and word not in seen:
            seen.add(word)
            out.append(word)
    return out


def _matches(row: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    for key, expected in filters.items():
        actual = row.get(key)
        if isinstance(expected, (list, tuple, set)):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


def _as_derivation(value: object) -> Derivation:
    try:
        return Derivation(str(value).strip().lower())
    except ValueError:
        return Derivation.LLM_GENERATED


def _as_groundedness(value: object) -> Groundedness:
    try:
        return Groundedness(str(value).strip().lower())
    except ValueError:
        return Groundedness.PARTIAL
