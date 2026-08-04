"""Discovery and planning: stable identity, classification, and incrementality."""

from __future__ import annotations

from pathlib import Path

import pytest

from structured_kb import discovery, planning
from structured_kb.extraction import base as extractors


class TestDiscovery:
    def test_catalogues_every_supported_file(self, landing: str) -> None:
        entries = discovery.discover(landing)
        assert len(entries) == 7
        assert all(e.enabled for e in entries)
        assert all(e.content_hash and e.content_hash.startswith("sha256:") for e in entries)

    def test_classifies_by_folder(self, landing: str) -> None:
        by_path = {e.relative_path: e for e in discovery.discover(landing)}
        assert by_path["policies/approval_thresholds.md"].category == "policy"
        assert by_path["procedures/escalation_handling.md"].category == "procedure"
        # The more specific rule must win over the shorter prefix.
        assert by_path["procedures/onboarding/agent_onboarding.md"].category == "onboarding"
        assert by_path["specifications/review_criteria.csv"].category == "specification"

    def test_source_id_is_path_derived_not_content_derived(self, tmp_path: Path) -> None:
        """An edited file keeps its identity, so changes are updates not inserts."""
        target = tmp_path / "policies" / "a.md"
        target.parent.mkdir(parents=True)
        target.write_text("# One\n\nfirst version", encoding="utf-8")
        before = discovery.discover(tmp_path)[0]

        target.write_text("# One\n\ncompletely different content", encoding="utf-8")
        after = discovery.discover(tmp_path)[0]

        assert before.source_id == after.source_id
        assert before.content_hash != after.content_hash

    def test_skips_office_lock_files(self, tmp_path: Path) -> None:
        (tmp_path / "real.md").write_text("# Real\n\nbody text here", encoding="utf-8")
        (tmp_path / "~$real.md").write_text("lock", encoding="utf-8")
        entries = discovery.discover(tmp_path)
        assert [e.file_name for e in entries] == ["real.md"]

    def test_ignores_unsupported_extensions(self, tmp_path: Path) -> None:
        (tmp_path / "keep.md").write_text("# Keep\n\nbody", encoding="utf-8")
        (tmp_path / "drop.exe").write_bytes(b"\x00\x01")
        assert [e.file_name for e in discovery.discover(tmp_path)] == ["keep.md"]

    def test_missing_landing_zone_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            discovery.discover(tmp_path / "nope")

    def test_manifest_round_trips(self, landing: str, tmp_path: Path) -> None:
        entries = discovery.discover(landing)
        path = tmp_path / "manifest.json"
        discovery.write_manifest(entries, path)
        assert discovery.load_manifest(path) == entries


class TestPlanning:
    def test_assigns_extractors_and_capabilities(self, landing: str) -> None:
        plan = planning.plan(discovery.discover(landing))
        by_path = {p.relative_path: p for p in plan}

        markdown = by_path["procedures/escalation_handling.md"]
        assert markdown.action == "extract"
        assert markdown.extractor == "markdown"

        csv = by_path["specifications/review_criteria.csv"]
        assert csv.extractor == "delimited"
        # A specification is table-heavy, so table extraction is required.
        assert csv.capabilities.tables is True

    def test_unchanged_sources_are_skipped_with_a_reason(self, landing: str) -> None:
        entries = discovery.discover(landing)
        versions = extractors.versions()
        state = {
            e.source_id: {
                "source_id": e.source_id,
                "status": "completed",
                "content_hash": e.content_hash,
                "extractor_version": versions.get("markdown", "1.0"),
            }
            for e in entries
        }

        plan = planning.plan(entries, state=state, extractor_versions=versions)
        markdown_entries = [p for p in plan if p.file_type == "markdown"]
        assert markdown_entries
        assert all(p.action == "skip" for p in markdown_entries)
        assert all("unchanged" in (p.skip_reason or "") for p in markdown_entries)

    def test_extractor_version_bump_invalidates_prior_output(self, landing: str) -> None:
        """Same content, new extractor version, so the output would differ."""
        entries = discovery.discover(landing)
        state = {
            e.source_id: {
                "source_id": e.source_id,
                "status": "completed",
                "content_hash": e.content_hash,
                "extractor_version": "0.9",
            }
            for e in entries
        }
        plan = planning.plan(entries, state=state, extractor_versions={"markdown": "1.1"})
        assert any(p.action == "extract" for p in plan if p.file_type == "markdown")

    def test_force_overrides_the_incremental_check(self, landing: str) -> None:
        entries = discovery.discover(landing)
        state = {
            e.source_id: {
                "source_id": e.source_id,
                "status": "completed",
                "content_hash": e.content_hash,
                "extractor_version": extractors.versions().get("markdown", "1.0"),
            }
            for e in entries
        }
        plan = planning.plan(entries, state=state, force=True)
        assert all(p.action == "extract" for p in plan)

    def test_selected_folders_mode(self, landing: str) -> None:
        plan = planning.plan(
            discovery.discover(landing),
            mode="selected_folders",
            selected_folders=["policies"],
        )
        extracting = [p for p in plan if p.action == "extract"]
        assert extracting
        assert all(p.relative_path.startswith("policies") for p in extracting)

    def test_discovery_only_mode_plans_nothing(self, landing: str) -> None:
        plan = planning.plan(discovery.discover(landing), mode="discovery_only")
        assert all(p.action == "skip" for p in plan)

    def test_unknown_mode_rejected(self, landing: str) -> None:
        with pytest.raises(ValueError, match="Unknown mode"):
            planning.plan(discovery.discover(landing), mode="sideways")

    def test_ordered_respects_priority(self, landing: str) -> None:
        plan = planning.plan(discovery.discover(landing))
        priorities = [p.priority for p in planning.ordered(plan)]
        assert priorities == sorted(priorities)

    def test_explain_groups_skip_reasons(self, landing: str) -> None:
        plan = planning.plan(discovery.discover(landing), mode="discovery_only")
        explanation = planning.explain(plan)
        assert "Skip reasons:" in explanation
        assert "discovery_only mode" in explanation

    def test_state_round_trips(self, tmp_path: Path) -> None:
        state = {"a": {"source_id": "a", "status": "completed"}}
        path = tmp_path / "state.json"
        planning.save_state(state, path)
        assert planning.load_state(path) == state

    def test_missing_state_file_is_empty_not_an_error(self, tmp_path: Path) -> None:
        assert planning.load_state(tmp_path / "absent.json") == {}
