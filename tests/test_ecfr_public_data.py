"""Public eCFR manifest and structure-preserving XML extraction."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from scripts.acquire_ecfr_demo import load_manifest

from structured_kb import Settings, authoring, chunking, discovery, pipeline, planning
from structured_kb.contracts import PlanEntry
from structured_kb.extraction.ecfr_xml import EcfrXmlExtractor
from structured_kb.indexing import InMemoryTableStore, LocalVectorIndex

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "data" / "fixtures" / "ecfr_part_211_excerpt.xml"
MANIFEST = ROOT / "data" / "manifests" / "ecfr_title21_demo.json"
GOLD = ROOT / "data" / "evaluation" / "ecfr_gold.json"


def ecfr_entry(plan_entry: PlanEntry) -> PlanEntry:
    return replace(
        plan_entry,
        file_name=FIXTURE.name,
        relative_path=f"legal/{FIXTURE.name}",
        file_type="xml",
        category="legal",
        extractor="ecfr_xml",
        extractor_version=EcfrXmlExtractor.version,
    )


class TestEcfrManifest:
    def test_pins_one_common_date_and_three_parts(self) -> None:
        manifest = load_manifest(MANIFEST)
        assert manifest.corpus_version == "2026-07-31"
        assert [item.part_number for item in manifest.documents] == [11, 210, 211]
        assert all("/full/2026-07-31/" in item.url for item in manifest.documents)
        assert all(len(item.sha256) == 64 for item in manifest.documents)

    def test_rejects_a_current_unpinned_url(self, tmp_path: Path) -> None:
        value = json.loads(MANIFEST.read_text(encoding="utf-8"))
        value["documents"][0]["url"] = (
            "https://www.ecfr.gov/api/versioner/v1/full/current/title-21.xml?part=11"
        )
        manifest = tmp_path / "bad.json"
        manifest.write_text(json.dumps(value), encoding="utf-8")
        with pytest.raises(ValueError, match="does not match manifest date"):
            load_manifest(manifest)

    def test_public_gold_has_unique_reviewed_cases(self) -> None:
        value = json.loads(GOLD.read_text(encoding="utf-8"))
        assert value["corpus_id"] == "ecfr-title21-demo-2026-07-31"
        assert value["review_status"]
        assert len(value["in_scope"]) == 5
        assert len(value["out_of_scope"]) == 2
        identifiers = [
            record["id"]
            for group in (value["in_scope"], value["out_of_scope"])
            for record in group
        ]
        assert len(identifiers) == len(set(identifiers))


class TestEcfrXmlExtractor:
    def test_discovery_and_planning_route_xml_to_ecfr(self, tmp_path: Path) -> None:
        target = tmp_path / "legal" / FIXTURE.name
        target.parent.mkdir()
        target.write_bytes(FIXTURE.read_bytes())

        [found] = discovery.discover(tmp_path)
        [planned] = planning.plan([found])

        assert found.file_type == "xml"
        assert planned.extractor == "ecfr_xml"

    def test_preserves_section_hierarchy_citation_and_paragraph_markers(
        self, plan_entry: PlanEntry
    ) -> None:
        result = EcfrXmlExtractor().extract(FIXTURE.as_posix(), ecfr_entry(plan_entry))

        assert result.confidence == 1.0
        assert result.metadata["part_number"] == "211"
        assert result.metadata["authority"]
        assert result.metadata["source"]
        assert len(result.sections) == 1

        section = result.sections[0]
        assert section.title == "§ 211.67 Equipment cleaning and maintenance."
        assert section.source_location == "ecfr:21 CFR 211.67"
        assert section.heading_path.endswith(
            "Subpart D—Equipment > § 211.67 Equipment cleaning and maintenance."
        )
        assert section.parent_section_id
        assert "(a) Equipment" in section.content
        assert "(c) Records" in section.content
        assert "§§ 211.180 and 211.182" in section.content

        [node] = result.metadata["nodes"]
        assert node["citation"] == "21 CFR 211.67"
        assert node["text_sha256"]

    def test_stable_ids_do_not_depend_on_input_path(self, plan_entry: PlanEntry) -> None:
        entry = ecfr_entry(plan_entry)
        first = EcfrXmlExtractor().extract(FIXTURE.as_posix(), entry)
        second = EcfrXmlExtractor().extract(FIXTURE.as_posix(), entry)
        assert first.sections[0].section_id == second.sections[0].section_id

    def test_hierarchy_survives_authoring_and_chunking(self, plan_entry: PlanEntry) -> None:
        result = EcfrXmlExtractor().extract(FIXTURE.as_posix(), ecfr_entry(plan_entry))
        documents = authoring.author(
            result,
            project_id="ecfr_demo",
            collection_id="title21_2026_07_31",
        )
        chunks = chunking.chunk_documents(
            documents,
            project_id="ecfr_demo",
            collection_id="title21_2026_07_31",
        )

        assert chunks
        assert chunks[0].heading_path.startswith(
            "PART 211—CURRENT GOOD MANUFACTURING PRACTICE"
        )
        assert " > Subpart D—Equipment > § 211.67 " in chunks[0].heading_path

    def test_malformed_or_wrong_root_xml_fails_honestly(
        self, tmp_path: Path, plan_entry: PlanEntry
    ) -> None:
        malformed = tmp_path / "malformed.xml"
        malformed.write_text("<DIV5>", encoding="utf-8")
        invalid = EcfrXmlExtractor().extract(
            malformed.as_posix(), ecfr_entry(plan_entry)
        )
        assert invalid.confidence == 0.0
        assert "invalid eCFR XML" in " ".join(invalid.warnings)

        wrong = tmp_path / "wrong.xml"
        wrong.write_text("<ROOT />", encoding="utf-8")
        invalid = EcfrXmlExtractor().extract(wrong.as_posix(), ecfr_entry(plan_entry))
        assert invalid.confidence == 0.0
        assert "TYPE=PART" in " ".join(invalid.warnings)

    def test_reprocessing_removes_stale_persisted_edges(self, tmp_path: Path) -> None:
        landing = tmp_path / "landing"
        landing.mkdir()
        source = landing / "title-21-part-211-2026-07-31.xml"
        source.write_bytes(FIXTURE.read_bytes())
        settings = Settings(
            landing_root=landing.as_posix(),
            extracted_root=(tmp_path / "extracted").as_posix(),
            kb_root=(tmp_path / "kb").as_posix(),
            state_root=(tmp_path / "state").as_posix(),
            project_id="ecfr_demo",
            collection_id="title21_2026_07_31",
        )
        store = InMemoryTableStore()
        index = LocalVectorIndex(settings.index_name)

        first = pipeline.run(settings, store=store, index=index)
        relation_table = settings.table(pipeline.RELATIONS_TABLE)
        assert first.relation_edges
        assert store.count(relation_table) > 0

        updated = source.read_text(encoding="utf-8").replace(
            "Records shall be kept as specified in §§ 211.180 and 211.182.",
            "Records shall be kept according to the applicable requirements.",
        )
        source.write_text(updated, encoding="utf-8")
        second = pipeline.run(settings, store=store, index=index)

        assert second.relation_edges == []
        assert second.relation_merge_stats["deleted"] > 0
        assert store.count(relation_table) == 0
