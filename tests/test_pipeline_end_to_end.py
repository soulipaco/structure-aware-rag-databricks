"""End-to-end pipeline, configuration, relations, observability, and evaluation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from structured_kb import Settings, pipeline, relations
from structured_kb.contracts import Derivation, ExtractionResult, Groundedness, ReferenceSet
from structured_kb.demo import (
    GOLDEN_QUERIES,
    OUT_OF_SCOPE_QUERIES,
    SYNTHETIC_MARKER,
    SyntheticCorpus,
)
from structured_kb.evaluation import evaluate
from structured_kb.indexing import InMemoryTableStore, LocalVectorIndex
from structured_kb.observability import JsonlSink, MemorySink, RunRecorder
from structured_kb.retrieval import RetrievalScope, Retriever
from structured_kb.sources import LocalDirectorySource, ManualUploadSource


@pytest.fixture
def run(settings: Settings, landing: str):
    """A completed pipeline run over the synthetic corpus."""
    store = InMemoryTableStore()
    index = LocalVectorIndex(settings.index_name)
    sink = MemorySink()
    recorder = RunRecorder(
        project_id=settings.project_id, collection_id=settings.collection_id, sink=sink
    )
    report = pipeline.run(settings, store=store, index=index, recorder=recorder)
    return report, store, index, sink, settings


class TestSettings:
    def test_defaults_are_valid_for_a_local_run(self) -> None:
        assert Settings().validate() == []

    def test_placeholders_are_obviously_fake(self) -> None:
        """No real endpoint or resource name may appear as a default."""
        settings = Settings()
        for value in (
            settings.llm_endpoint, settings.embedding_endpoint, settings.vector_endpoint
        ):
            assert value.startswith("REPLACE_WITH_")

    def test_remote_validation_flags_the_placeholders(self) -> None:
        problems = Settings().validate(require_remote=True)
        assert any("placeholder" in p for p in problems)
        assert any("DATABRICKS_HOST" in p for p in problems)

    def test_enabling_the_model_without_an_endpoint_is_invalid(self) -> None:
        problems = Settings(llm_enabled=True).validate()
        assert any("llm_endpoint is still a placeholder" in p for p in problems)

    def test_rejects_out_of_range_values(self) -> None:
        assert Settings(top_k=0).validate()
        assert Settings(similarity_threshold=1.5).validate()
        assert Settings(max_context_tokens=1).validate()

    def test_unset_threshold_is_valid(self) -> None:
        assert Settings(similarity_threshold=None).validate() == []

    def test_from_env_coerces_types(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("KB_TOP_K", "3")
        monkeypatch.setenv("KB_SIMILARITY_THRESHOLD", "0.42")
        monkeypatch.setenv("KB_DRY_RUN", "true")
        monkeypatch.setenv("KB_PROJECT_ID", "envproj")

        settings = Settings.from_env()
        assert settings.top_k == 3
        assert settings.similarity_threshold == pytest.approx(0.42)
        assert settings.dry_run is True
        assert settings.project_id == "envproj"

    def test_explicit_overrides_beat_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("KB_TOP_K", "3")
        assert Settings.from_env(top_k=9).top_k == 9

    def test_credentials_are_redacted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DATABRICKS_TOKEN", "should-never-be-printed")
        redacted = Settings.from_env().redacted()
        assert redacted["token"] == "<set>"
        assert "should-never-be-printed" not in str(redacted)

    def test_index_name_is_per_collection(self) -> None:
        settings = Settings(collection_id="a-b-c")
        assert settings.index_name.endswith("kb_index_a_b_c")

    def test_repr_never_leaks_the_token(self) -> None:
        assert "secret" not in repr(Settings(token="secret"))


class TestSources:
    def test_local_directory_copies_and_then_skips(self, tmp_path: Path) -> None:
        upstream = tmp_path / "up"
        upstream.mkdir()
        (upstream / "a.md").write_text("# A\n\nbody", encoding="utf-8")

        connector = LocalDirectorySource(upstream)
        first = connector.transfer(tmp_path / "landing")
        second = connector.transfer(tmp_path / "landing")

        assert first.copied == 1
        assert second.skipped == 1
        assert not second.failed

    def test_missing_source_directory_is_reported_not_raised(self, tmp_path: Path) -> None:
        report = LocalDirectorySource(tmp_path / "absent").transfer(tmp_path / "landing")
        assert report.failed
        assert "not found" in report.failed[0].reason

    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        upstream = tmp_path / "up"
        upstream.mkdir()
        (upstream / "a.md").write_text("# A\n\nbody", encoding="utf-8")

        report = LocalDirectorySource(upstream).transfer(tmp_path / "landing", dry_run=True)
        assert report.copied == 1
        assert not (tmp_path / "landing" / "a.md").exists()

    def test_manual_upload_is_a_no_op(self, tmp_path: Path) -> None:
        report = ManualUploadSource().transfer(tmp_path)
        assert report.copied == 0
        assert not report.failed


class TestRelations:
    def _result(self, text: str, source_id: str = "s1") -> ExtractionResult:
        return ExtractionResult(
            source_id=source_id, relative_path="a.md", file_name="a.md",
            file_type="markdown", category="procedure", extractor="markdown",
            extractor_version="1.1", text=text,
        )

    def test_captures_a_full_title_cased_phrase(self) -> None:
        """A non-greedy quantifier would capture only the first word."""
        detected = relations.detect(
            self._result("See also the Approval Thresholds document for the schedule.")
        )
        assert "Approval Thresholds" in detected.unresolved

    def test_captures_file_mentions(self) -> None:
        detected = relations.detect(self._result("Refer to missing_playbook.md for the script."))
        assert any("missing_playbook.md" in c for c in detected.unresolved)

    def test_ignores_vague_back_references(self) -> None:
        detected = relations.detect(self._result("See the following. Refer to it below."))
        assert detected.unresolved == []

    def test_resolution_is_conservative_about_ambiguity(self) -> None:
        detected = [ReferenceSet("s1", "a.md", unresolved=["Shared Title"])]
        resolved = relations.resolve(
            detected, {"s2": "shared_title.md", "s3": "shared_title.md"}
        )
        # Two candidate targets, so no edge is asserted.
        assert resolved[0].resolved == []
        assert resolved[0].unresolved == ["Shared Title"]

    def test_resolution_matches_a_unique_normalised_title(self) -> None:
        detected = [ReferenceSet("s1", "a.md", unresolved=["Approval Thresholds"])]
        resolved = relations.resolve(detected, {"s2": "approval_thresholds.md"})
        assert resolved[0].resolved[0]["target_source_id"] == "s2"
        assert resolved[0].unresolved == []

    def test_self_references_are_ignored(self) -> None:
        detected = [ReferenceSet("s1", "a.md", unresolved=["Approval Thresholds"])]
        resolved = relations.resolve(detected, {"s1": "approval_thresholds.md"})
        assert resolved[0].resolved == []

    def test_graph_lists_resolved_edges_only(self) -> None:
        sets = [ReferenceSet("s1", "a.md", resolved=[{"target_source_id": "s2", "mention": "x", "method": "y"}])]
        assert relations.graph(sets) == {"s1": ["s2"]}


class TestObservability:
    def test_records_are_scoped_to_a_batch(self) -> None:
        sink = MemorySink()
        with RunRecorder(project_id="p", collection_id="c", sink=sink) as recorder:
            recorder.log("discovery", "INFO", "found files")
            batch_id = recorder.batch_id

        rows = sink.rows(RunRecorder.PROCESSING_TABLE)
        assert rows and all(r["batch_id"] == batch_id for r in rows)

    def test_flushes_even_when_the_run_fails(self) -> None:
        sink = MemorySink()
        with (
            pytest.raises(RuntimeError),
            RunRecorder(project_id="p", collection_id="c", sink=sink) as recorder,
        ):
            recorder.log("extraction", "ERROR", "it broke")
            raise RuntimeError("boom")
        assert sink.rows(RunRecorder.PROCESSING_TABLE)

    def test_rejects_an_unknown_level(self) -> None:
        recorder = RunRecorder(project_id="p", collection_id="c")
        with pytest.raises(ValueError, match="level must be"):
            recorder.log("discovery", "TRACE", "nope")

    def test_retrieval_log_separates_candidates_from_included(self, run) -> None:
        """Without both, a bad answer cannot be attributed to retrieval or selection."""
        _report, store, index, sink, settings = run
        rows = store.read(settings.table(pipeline.CHUNKS_TABLE))
        retriever = Retriever(index=index, settings=settings, rows=rows)
        scope = RetrievalScope(settings.project_id, settings.collection_id)

        result = retriever.retrieve("requester waiting suspended target", scope)
        candidates = [
            {"chunk_id": f"extra{i}", "similarity": 0.99} for i in range(5)
        ]
        recorder = RunRecorder(
            project_id=settings.project_id, collection_id=settings.collection_id, sink=sink
        )
        record = recorder.log_retrieval(result, top_k=8, candidates=candidates)

        assert record.similarity_threshold == result.threshold
        assert record.dropped_by_budget == 5 - len(result.chunks)

    def test_jsonl_sink_appends(self, tmp_path: Path) -> None:
        sink = JsonlSink(tmp_path)
        sink.write("processing_logs", [{"a": 1}])
        sink.write("processing_logs", [{"a": 2}])
        lines = (tmp_path / "processing_logs.jsonl").read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2


class TestPipelineEndToEnd:
    def test_produces_documents_chunks_and_an_index(self, run) -> None:
        report, _store, _index, _sink, _settings = run

        assert len(report.manifest) == 7
        assert report.extractions
        assert report.documents
        assert report.raw_chunks
        assert report.knowledge_chunks
        assert report.indexing is not None
        assert report.indexing.rows_indexed > 0
        assert not report.failures

    def test_writes_authored_documents_to_disk(self, run) -> None:
        report, _, _, _, settings = run
        for document in report.documents:
            assert (Path(settings.kb_root) / document.relative_path).exists()

    def test_all_chunks_are_attributed(self, run) -> None:
        report, _, _, _, _ = run
        assert all(
            c.derivation in (Derivation.OBSERVED, Derivation.LLM_GENERATED)
            for c in report.knowledge_chunks
        )
        assert all(c.content_hash for c in report.knowledge_chunks)

    def test_metadata_chunks_are_excluded_from_the_index(self, run) -> None:
        report, _, _, _, _ = run
        excluded = [c for c in report.knowledge_chunks if not c.indexable]
        assert excluded
        assert all(c.groundedness is Groundedness.NOT_APPLICABLE for c in excluded)

    def test_a_second_run_skips_unchanged_sources(self, settings: Settings, landing: str) -> None:
        """The incremental path is what makes re-running cheap."""
        store = InMemoryTableStore()
        index = LocalVectorIndex(settings.index_name)

        first = pipeline.run(settings, store=store, index=index)
        assert first.extractions

        second = pipeline.run(settings, store=store, index=index)
        assert second.extractions == []
        assert all(p.action == "skip" for p in second.plan)

    def test_changed_source_replaces_only_its_rows_and_retains_full_state(
        self, settings: Settings, landing: str
    ) -> None:
        store = InMemoryTableStore()
        index = LocalVectorIndex(settings.index_name)
        pipeline.run(settings, store=store, index=index)

        table = settings.table(pipeline.CHUNKS_TABLE)
        before = store.read(table)
        changed_path = Path(landing) / "policies" / "approval_thresholds.md"
        changed_path.write_text(
            "# Approval Thresholds\n\n## Replacement\n\n"
            "All replacement approvals require a recorded decision.\n",
            encoding="utf-8",
        )

        second = pipeline.run(settings, store=store, index=index)
        after = store.read(table)
        assert len(second.extractions) == 1

        def source_documents(rows: list[dict[str, object]]) -> set[str]:
            return {
                str(json.loads(str(row["source_ref_json"]))["document"])
                for row in rows
            }

        assert source_documents(before) - {"policies/approval_thresholds.md"} <= source_documents(after)
        changed_rows = [
            row
            for row in after
            if json.loads(str(row["source_ref_json"]))["document"]
            == "policies/approval_thresholds.md"
        ]
        assert len(changed_rows) == len(second.knowledge_chunks)
        assert second.indexing is not None
        assert second.indexing.merge_stats["deleted"] > 0

        state = json.loads(
            (Path(settings.state_root) / "extraction_state.json").read_text(encoding="utf-8")
        )
        assert len(state) == len(second.manifest)

        retriever = Retriever(index=index, settings=settings, rows=after)
        unchanged = retriever.retrieve(
            "waiting requester response target",
            RetrievalScope(settings.project_id, settings.collection_id),
        )
        assert unchanged.used

    def test_dry_run_touches_nothing(self, settings: Settings, landing: str) -> None:
        settings.dry_run = True
        store = InMemoryTableStore()
        report = pipeline.run(settings, store=store, index=LocalVectorIndex("i"))

        assert report.documents
        assert report.indexing is None
        assert store.count(settings.table(pipeline.CHUNKS_TABLE)) == 0

    def test_an_unreadable_file_does_not_abort_the_run(
        self, settings: Settings, landing: str
    ) -> None:
        # A directory named like a markdown file cannot be read as one.
        (Path(landing) / "policies" / "broken.md").mkdir()
        report = pipeline.run(settings, store=InMemoryTableStore(), index=LocalVectorIndex("i"))
        # Everything else still processed.
        assert report.extractions

    def test_invalid_settings_are_rejected_up_front(self, settings: Settings) -> None:
        settings.top_k = 0
        with pytest.raises(ValueError, match="Invalid settings"):
            pipeline.run(settings)

    def test_run_is_logged(self, run) -> None:
        _report, _, _, sink, _ = run
        stages = {r["stage"] for r in sink.rows(RunRecorder.PROCESSING_TABLE)}
        assert {"discovery", "planning", "extraction", "authoring", "chunking"} <= stages

    def test_summary_is_readable(self, run) -> None:
        report, _, _, _, _ = run
        summary = report.summary()
        assert "discovered" in summary
        assert "knowledge chunks" in summary


class TestEvaluation:
    def test_finds_the_expected_documents(self, run) -> None:
        _report, store, index, _, settings = run
        retriever = Retriever(
            index=index, settings=settings, rows=store.read(settings.table(pipeline.CHUNKS_TABLE))
        )
        evaluation = evaluate(
            retriever,
            RetrievalScope(settings.project_id, settings.collection_id),
            golden=GOLDEN_QUERIES,
            out_of_scope=OUT_OF_SCOPE_QUERIES,
        )

        # Not asserted at 100%: the local index is TF-IDF, which has no
        # stemming or semantic generalisation. The known miss is documented in
        # docs/evaluation.md, and an embedding backend is what closes it.
        assert evaluation.hit_rate >= 0.8
        assert evaluation.evidence_rate >= 0.8
        assert evaluation.mrr >= 0.8

    def test_abstains_on_out_of_scope_queries(self, run) -> None:
        """A system that always answers is the dangerous failure mode."""
        _report, store, index, _, settings = run
        retriever = Retriever(
            index=index, settings=settings, rows=store.read(settings.table(pipeline.CHUNKS_TABLE))
        )
        evaluation = evaluate(
            retriever,
            RetrievalScope(settings.project_id, settings.collection_id),
            golden=(),
            out_of_scope=OUT_OF_SCOPE_QUERIES,
        )
        assert evaluation.abstention_rate == 1.0
        assert evaluation.false_answers() == []

    def test_summary_lists_misses(self, run) -> None:
        _report, store, index, _, settings = run
        retriever = Retriever(
            index=index, settings=settings, rows=store.read(settings.table(pipeline.CHUNKS_TABLE))
        )
        evaluation = evaluate(
            retriever,
            RetrievalScope(settings.project_id, settings.collection_id),
            golden=[{"query": "nonexistent topic entirely", "expect_document": "nope.md"}],
        )
        assert "Misses" in evaluation.summary()


class TestSyntheticFixtures:
    def test_every_fixture_is_marked_synthetic(self, tmp_path: Path) -> None:
        corpus = SyntheticCorpus()
        assert corpus.is_synthetic
        corpus.materialise(tmp_path)

        for relative in corpus.materialise(tmp_path):
            text = (tmp_path / relative).read_text(encoding="utf-8")
            # Structured formats carry the marker in the licence note instead.
            if relative.endswith(".md"):
                assert SYNTHETIC_MARKER in text

    def test_licence_note_is_present(self) -> None:
        assert SyntheticCorpus().license_note
