"""Indexing and retrieval: scoping, thresholds, hierarchical expansion, budgets."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from structured_kb import chunking
from structured_kb.config import Settings
from structured_kb.contracts import Derivation, DocumentProvenance, Groundedness, KbDocument
from structured_kb.enrichment import enrich
from structured_kb.enrichment.llm import PassthroughClient
from structured_kb.indexing import (
    EMBEDDED_COLUMN,
    InMemoryTableStore,
    LocalVectorIndex,
    SearchHit,
    write_and_sync,
)
from structured_kb.relations import build_cfr_chunk_edges, detect_cfr_citations
from structured_kb.retrieval import (
    KEYWORD_THRESHOLD,
    RetrievalScope,
    Retriever,
    assemble_context,
)

TABLE = "portfolio_catalog.knowledge_base.knowledge_chunks"


def build(body: str, *, project_id: str = "p1", collection_id: str = "c1", document_id: str = "d1"):
    """Chunk, enrich, and index one document. Returns (rows, index)."""
    document = KbDocument(
        title="Doc",
        body=body,
        provenance=DocumentProvenance(document_id=document_id, source_file="procedures/doc.md"),
        relative_path="procedures/doc.md",
    )
    chunks = chunking.chunk_document(
        document, project_id=project_id, collection_id=collection_id
    )
    enriched = enrich(chunks, client=PassthroughClient())

    store = InMemoryTableStore()
    index = LocalVectorIndex("test_index")
    write_and_sync(enriched, store=store, index=index, table=TABLE)
    return store.read(TABLE), index


NESTED_BODY = (
    "## Response Targets\n\n"
    "Standard requests receive a first response within 8 business hours.\n\n"
    "### Priority Requests\n\n"
    "Priority requests receive a first response within 2 business hours.\n\n"
    "### Exceptions\n\n"
    "Targets are suspended while a request waits on information from the requester.\n\n"
    "## Escalation Tiers\n\n"
    "Tier two may approve spending up to 500 EUR without further sign-off.\n"
)


class TestTableStore:
    def test_merge_is_idempotent(self) -> None:
        store = InMemoryTableStore()
        rows = [{"chunk_id": "a", "content_hash": "h1", "indexable": True}]

        first = store.merge(TABLE, rows, key="chunk_id")
        second = store.merge(TABLE, rows, key="chunk_id")

        assert first["inserted"] == 1
        assert second["unchanged"] == 1
        assert second["inserted"] == 0
        assert store.count(TABLE) == 1

    def test_changed_content_updates(self) -> None:
        store = InMemoryTableStore()
        store.merge(TABLE, [{"chunk_id": "a", "content_hash": "h1"}], key="chunk_id")
        stats = store.merge(TABLE, [{"chunk_id": "a", "content_hash": "h2"}], key="chunk_id")
        assert stats["updated"] == 1

    def test_stale_deletion_never_crosses_scope(self) -> None:
        store = InMemoryTableStore()
        store.merge(
            TABLE,
            [
                {"chunk_id": "keep", "project_id": "p", "collection_id": "c1"},
                {"chunk_id": "stale", "project_id": "p", "collection_id": "c1"},
                {"chunk_id": "neighbour", "project_id": "p", "collection_id": "c2"},
            ],
            key="chunk_id",
        )
        deleted = store.delete_missing(
            TABLE,
            key="chunk_id",
            active_keys={"keep"},
            filters={"project_id": "p", "collection_id": "c1"},
        )
        assert deleted == 1
        assert {row["chunk_id"] for row in store.read(TABLE)} == {"keep", "neighbour"}


class TestIndexing:
    def test_only_indexable_chunks_are_synced(self, meta_document: KbDocument) -> None:
        chunks = chunking.chunk_document(meta_document)
        enriched = enrich(chunks, client=PassthroughClient())

        store = InMemoryTableStore()
        index = LocalVectorIndex("test_index")
        report = write_and_sync(enriched, store=store, index=index, table=TABLE)

        # Every chunk is persisted for audit; only some are indexed.
        assert report.rows_written == len(enriched)
        assert report.rows_indexed < report.rows_written
        assert report.rows_indexed == report.rows_indexable

    def test_embedded_column_is_the_retrieval_text(self) -> None:
        assert EMBEDDED_COLUMN == "retrieval_text"
        assert LocalVectorIndex("i").embedded_column() == EMBEDDED_COLUMN

    def test_wrong_embedded_column_produces_a_warning(self) -> None:
        class WrongColumnIndex(LocalVectorIndex):
            def embedded_column(self) -> str | None:
                return "evidence_text"

        _, _ = build(NESTED_BODY)
        chunks = enrich(
            chunking.chunk_document(
                KbDocument(
                    title="D", body=NESTED_BODY,
                    provenance=DocumentProvenance(document_id="d1", source_file="a.md"),
                    relative_path="a.md",
                )
            ),
            client=PassthroughClient(),
        )
        report = write_and_sync(
            chunks, store=InMemoryTableStore(), index=WrongColumnIndex("i"), table=TABLE
        )
        assert any("recreate the index" in w for w in report.warnings)

    def test_no_indexable_chunks_is_reported(self, meta_document: KbDocument) -> None:
        """A document that is entirely metadata leaves the index alone."""
        body = "## Source\n\nfrom the export\n\n## Scope\n\ninternal only\n"
        document = KbDocument(
            title="D", body=body,
            provenance=DocumentProvenance(document_id="d1", source_file="a.md"),
            relative_path="a.md",
        )
        enriched = enrich(chunking.chunk_document(document), client=PassthroughClient())
        report = write_and_sync(
            enriched, store=InMemoryTableStore(), index=LocalVectorIndex("i"), table=TABLE
        )
        assert report.rows_indexed == 0
        assert any("no indexable chunks" in w for w in report.warnings)

    def test_filters_support_only_equality_and_membership(self) -> None:
        """Matching a real vector index's operators, so nothing over-fits locally."""
        _rows, index = build(NESTED_BODY)
        assert index.search("response", top_k=5, filters={"project_id": "p1"})
        assert not index.search("response", top_k=5, filters={"project_id": "other"})
        assert index.search("response", top_k=5, filters={"project_id": ["p1", "p2"]})


class TestScoping:
    def test_other_collections_are_never_scored(self) -> None:
        rows, index = build(NESTED_BODY, project_id="p1", collection_id="c1")
        retriever = Retriever(index=index, settings=Settings(), rows=rows)

        inside = retriever.retrieve(
            "response target", RetrievalScope(project_id="p1", collection_id="c1")
        )
        outside = retriever.retrieve(
            "response target", RetrievalScope(project_id="p1", collection_id="other")
        )

        assert inside.used
        assert not outside.used

    def test_scope_filters_include_the_indexable_guard(self) -> None:
        """A stale index still holding metadata chunks must not serve them."""
        filters = RetrievalScope(project_id="p1", collection_id="c1").as_filters()
        assert filters["indexable"] is True


class TestThresholds:
    def test_threshold_comes_from_the_backend(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "response target", RetrievalScope(project_id="p1", collection_id="c1")
        )
        assert result.threshold == index.default_threshold

    def test_configured_override_wins(self) -> None:
        rows, index = build(NESTED_BODY)
        settings = Settings(similarity_threshold=0.99)
        retriever = Retriever(index=index, settings=settings, rows=rows)
        result = retriever.retrieve(
            "response target", RetrievalScope(project_id="p1", collection_id="c1")
        )
        assert result.threshold == 0.99
        assert result.status == "not_found"

    def test_explicit_argument_wins_over_everything(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(similarity_threshold=0.99), rows=rows)
        result = retriever.retrieve(
            "response target",
            RetrievalScope(project_id="p1", collection_id="c1"),
            similarity_threshold=0.01,
        )
        assert result.threshold == 0.01
        assert result.used

    def test_keyword_path_uses_its_own_scale(self) -> None:
        rows, _ = build(NESTED_BODY)
        retriever = Retriever(index=None, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "response target suspended requester",
            RetrievalScope(project_id="p1", collection_id="c1"),
        )
        assert result.retrieval_path == "keyword"
        assert result.threshold == KEYWORD_THRESHOLD

    def test_low_confidence_is_relative_to_the_threshold(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "requester waiting suspended targets",
            RetrievalScope(project_id="p1", collection_id="c1"),
        )
        assert result.used
        # A strong match sits well clear of the bar.
        assert result.max_similarity > result.threshold


class TestHierarchicalExpansion:
    def test_parent_context_is_attached_to_a_leaf_hit(self) -> None:
        """The case flat chunking gets wrong: the target lives in the parent."""
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)

        result = retriever.retrieve(
            "does waiting on the requester suspend the target",
            RetrievalScope(project_id="p1", collection_id="c1"),
        )
        assert result.used
        hit = result.chunks[0]
        assert "suspended" in hit.evidence_text
        # The 8-hour target is in the parent section, not in the hit itself.
        assert "8 business hours" not in hit.evidence_text
        assert "8 business hours" in hit.expanded_context

    def test_expansion_can_be_disabled(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "does waiting on the requester suspend the target",
            RetrievalScope(project_id="p1", collection_id="c1"),
            expand=False,
        )
        assert result.used
        assert all(not c.expanded_context for c in result.chunks)

    def test_expansion_never_crosses_document_boundaries(self) -> None:
        rows_a, _ = build(NESTED_BODY, document_id="dA")
        rows_b, _ = build(NESTED_BODY, document_id="dB")
        combined = rows_a + rows_b

        index = LocalVectorIndex("i")
        index.sync([r for r in combined if r.get("indexable")])
        retriever = Retriever(index=index, settings=Settings(), rows=combined)

        result = retriever.retrieve(
            "does waiting on the requester suspend the target",
            RetrievalScope(project_id="p1", collection_id="c1"),
        )
        assert result.used
        # Both documents share heading paths; expansion must stay within one.
        for chunk in result.chunks:
            assert chunk.expanded_context.count("Standard requests receive") <= 1

    def test_expansion_respects_the_token_budget(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "does waiting on the requester suspend the target",
            RetrievalScope(project_id="p1", collection_id="c1"),
            max_context_tokens=60,
        )
        assert result.token_estimate <= 60 or len(result.chunks) == 1


class TestCfrRelationshipExpansion:
    CFR_BODY = (
        "## § 211.3 Definitions.\n\n"
        "The definitions set forth in § 210.3 of this chapter apply in this part.\n\n"
        "## § 210.3 Definitions.\n\n"
        "Batch means a specific quantity intended to have uniform character and quality.\n\n"
        "## § 211.67 Equipment cleaning and maintenance.\n\n"
        "Records shall be kept as specified in §§ 211.180 and 211.182.\n\n"
        "## § 211.180 General requirements.\n\n"
        "Records shall be retained for at least one year after expiration.\n\n"
        "## § 211.182 Equipment cleaning and use log.\n\n"
        "A written record of major equipment cleaning shall be included.\n"
    )

    def test_parser_preserves_exact_multiple_citations(self) -> None:
        citations = detect_cfr_citations(
            "See § 210.3 and records in §§ 211.180 and 211.182; not naked 999.1."
        )
        assert [item.canonical for item in citations] == [
            "21 CFR 210.3",
            "21 CFR 211.180",
            "21 CFR 211.182",
        ]

    def test_persisted_edges_resolve_exact_targets_and_keep_missing_targets(self) -> None:
        document = KbDocument(
            title="CFR",
            body=self.CFR_BODY + "\n## § 211.200 Other.\n\nSee § 999.1.\n",
            provenance=DocumentProvenance(
                document_id="cfr-document",
                source_file="title-21-part-211-2026-07-31.xml",
            ),
            relative_path="title-21-part-211-2026-07-31.xml",
        )
        chunks = enrich(
            chunking.chunk_document(
                document, project_id="p1", collection_id="c1"
            ),
            client=PassthroughClient(),
        )
        edges = build_cfr_chunk_edges(chunks, project_id="p1", collection_id="c1")

        resolved = {edge.target_citation for edge in edges if edge.resolution_status == "resolved"}
        missing = {edge.target_citation for edge in edges if edge.resolution_status == "out_of_corpus"}
        assert {"21 CFR 210.3", "21 CFR 211.180", "21 CFR 211.182"} <= resolved
        assert "21 CFR 999.1" in missing
        assert all(edge.corpus_version == "2026-07-31" for edge in edges)
        assert all(len(edge.to_row()["content_hash"]) == 64 for edge in edges)

        store = InMemoryTableStore()
        index = LocalVectorIndex("persisted-edge-index")
        write_and_sync(chunks, store=store, index=index, table=TABLE)
        edge_rows = [edge.to_row() for edge in edges]
        store.merge("relation_edges", edge_rows, key="edge_id")
        retriever = Retriever(
            index=index,
            settings=Settings(),
            rows=store.read(TABLE),
            relation_rows=store.read("relation_edges"),
        )
        result = retriever.retrieve(
            "which definitions apply in part 211",
            RetrievalScope("p1", "c1"),
            top_k=1,
            expand_relations=True,
        )
        assert any(
            chunk.retrieval_path == "relation" and "§ 210.3" in chunk.heading_path
            for chunk in result.chunks
        )

    def test_one_hop_target_is_a_separately_citable_chunk(self) -> None:
        rows, index = build(self.CFR_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        scope = RetrievalScope("p1", "c1")

        baseline = retriever.retrieve(
            "which definitions apply in part 211", scope, top_k=1,
        )
        expanded = retriever.retrieve(
            "which definitions apply in part 211",
            scope,
            top_k=1,
            expand_relations=True,
        )

        assert len(baseline.chunks) == 1
        assert "§ 211.3" in baseline.chunks[0].heading_path
        assert [chunk.retrieval_path for chunk in expanded.chunks] == [
            "vector",
            "relation",
        ]
        assert "§ 210.3" in expanded.chunks[1].heading_path
        assert len(expanded.citations()) == 2

    def test_multiple_targets_expand_once_and_respect_scope(self) -> None:
        rows, index = build(self.CFR_BODY)
        other_rows, _ = build(
            "## § 211.67 Equipment cleaning.\n\nSee § 211.180.\n\n"
            "## § 211.180 General requirements.\n\nSHOULD NOT CROSS COLLECTIONS.\n",
            collection_id="other",
            document_id="other-document",
        )
        combined = rows + other_rows
        index.sync([row for row in combined if row.get("indexable")])
        retriever = Retriever(index=index, settings=Settings(), rows=combined)
        result = retriever.retrieve(
            "equipment cleaning records specified in 211.67",
            RetrievalScope("p1", "c1"),
            top_k=1,
            expand_relations=True,
        )

        headings = [chunk.heading_path for chunk in result.chunks]
        assert any("§ 211.180" in heading for heading in headings)
        assert any("§ 211.182" in heading for heading in headings)
        assert len({chunk.chunk_id for chunk in result.chunks}) == len(result.chunks)
        assert all("SHOULD NOT CROSS" not in chunk.evidence_text for chunk in result.chunks)

    def test_out_of_corpus_target_is_not_fabricated(self) -> None:
        rows, index = build("## § 211.1 Scope.\n\nSee § 999.1 for another rule.\n")
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "scope another rule",
            RetrievalScope("p1", "c1"),
            top_k=1,
            expand_relations=True,
        )
        assert len(result.chunks) == 1
        assert result.retrieval_path == "vector"


class TestRetrievalOutcomes:
    def test_no_index_and_no_rows_is_skipped_not_not_found(self) -> None:
        retriever = Retriever(index=None, settings=Settings(), rows=[])
        result = retriever.retrieve("anything", RetrievalScope("p1", "c1"))
        assert result.status == "skipped"
        assert result.missing_reason == "no_index_configured_for_collection"

    def test_empty_query_is_rejected(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        assert retriever.retrieve("   ", RetrievalScope("p1", "c1")).status == "not_found"

    def test_a_miss_reports_a_machine_readable_reason(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "annual leave entitlement payroll provider",
            RetrievalScope(project_id="p1", collection_id="c1"),
        )
        assert result.status == "not_found"
        assert result.missing_reason == "no_chunks_above_similarity_threshold"

    def test_retrieval_errors_are_captured_not_raised(self) -> None:
        class ExplodingIndex(LocalVectorIndex):
            @property
            def exists(self) -> bool:
                return True

            def search(
                self,
                query: str,
                *,
                top_k: int,
                filters: Mapping[str, Any] | None = None,
            ) -> list[SearchHit]:
                raise RuntimeError("index unavailable")

        retriever = Retriever(index=ExplodingIndex("i"), settings=Settings(), rows=[])
        result = retriever.retrieve("anything", RetrievalScope("p1", "c1"))
        assert result.status == "error"
        assert "index unavailable" in (result.error or "")

    def test_citations_carry_quotability(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "requester waiting suspended", RetrievalScope("p1", "c1")
        )
        assert result.used
        citations = result.citations()
        assert all("chunk_id" in c and "quotable" in c for c in citations)

    def test_only_observed_grounded_text_is_quotable(self) -> None:
        from structured_kb.contracts import RetrievedChunk

        observed = RetrievedChunk(
            chunk_id="a", document_id="d", relative_path="p", heading_path="h",
            evidence_text="t", similarity=0.9,
            derivation=Derivation.OBSERVED, groundedness=Groundedness.GROUNDED,
        )
        generated = RetrievedChunk(
            chunk_id="b", document_id="d", relative_path="p", heading_path="h",
            evidence_text="t", similarity=0.9,
            derivation=Derivation.LLM_GENERATED, groundedness=Groundedness.GROUNDED,
        )
        assert observed.is_quotable
        assert not generated.is_quotable


class TestContextAssembly:
    def test_a_hit_renders_provenance_and_an_instruction(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve("requester waiting suspended", RetrievalScope("p1", "c1"))

        rendered = assemble_context(result)
        assert "relevant_context_found" in rendered
        assert "derivation:" in rendered
        assert "groundedness:" in rendered
        assert "quotable:" in rendered
        assert "Cite the chunk_id" in rendered

    def test_a_miss_renders_a_reason_and_forbids_prior_knowledge(self) -> None:
        """Silence invites the model to answer from its own priors."""
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve("annual leave payroll", RetrievalScope("p1", "c1"))

        rendered = assemble_context(result)
        assert "no_relevant_context_found" in rendered
        assert "Reason:" in rendered
        assert "Do not answer from prior knowledge" in rendered

    def test_expanded_context_is_labelled_as_not_the_citation(self) -> None:
        rows, index = build(NESTED_BODY)
        retriever = Retriever(index=index, settings=Settings(), rows=rows)
        result = retriever.retrieve(
            "does waiting on the requester suspend the target", RetrievalScope("p1", "c1")
        )
        rendered = assemble_context(result)
        assert "surrounding context" in rendered
        assert "cite the source above, not this" in rendered
