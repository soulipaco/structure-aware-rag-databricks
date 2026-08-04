"""Authoring and chunking: the provenance contract and hierarchy preservation."""

from __future__ import annotations

from dataclasses import replace

from structured_kb import authoring, chunking
from structured_kb.chunking import SectionTree
from structured_kb.config import META_SECTION_HEADINGS
from structured_kb.contracts import (
    DocumentProvenance,
    ExtractionResult,
    KbDocument,
    QualityReport,
    ReferenceSet,
    Section,
)


def make_result(**overrides: object) -> ExtractionResult:
    result = ExtractionResult(
        source_id="src001",
        relative_path="procedures/example.md",
        file_name="example.md",
        file_type="markdown",
        category="procedure",
        extractor="markdown",
        extractor_version="1.1",
        text="## Alpha\n\nalpha body\n\n## Beta\n\nbeta body",
        sections=[
            Section("s1", "Alpha", "alpha body", "heading:## Alpha", 2, "Alpha"),
            Section("s2", "Beta", "beta body", "heading:## Beta", 2, "Beta"),
        ],
    )
    return replace(result, **overrides)


class TestProvenanceContract:
    def test_metadata_goes_to_front_matter_not_the_body(self) -> None:
        """Body prose becomes chunks, so metadata in the body pollutes the index."""
        documents = authoring.author(make_result())
        rendered = authoring.render(documents[0])
        front_matter, body = authoring.parse_front_matter(rendered)

        assert "source_file" in front_matter
        assert "confidence" in front_matter
        for key in ("source_file", "extraction_method", "confidence"):
            assert key not in body

    def test_front_matter_round_trips_with_types_intact(self) -> None:
        references = ReferenceSet(
            source_id="src001",
            file_name="example.md",
            resolved=[{"target_source_id": "src002", "mention": "Other Doc", "method": "x"}],
            unresolved=["Missing Doc"],
        )
        documents = authoring.author(make_result(), references=references)
        front_matter, _ = authoring.parse_front_matter(authoring.render(documents[0]))

        assert isinstance(front_matter["references"], list)
        assert isinstance(front_matter["unresolved_references"], list)
        assert front_matter["ocr_used"] is False
        assert isinstance(front_matter["confidence"], float)

    def test_supporting_metadata_is_empty_when_no_evidence_exists(self) -> None:
        """Absence of evidence is recorded as empty, never invented."""
        provenance = authoring.author(make_result())[0].provenance
        assert provenance.references == []
        assert provenance.unresolved_references == []
        assert provenance.account_id == ""
        assert provenance.form_id == ""
        assert provenance.evidence_flags()["references"] is False

    def test_evidence_flags_report_what_was_found(self) -> None:
        references = ReferenceSet("src001", "example.md", unresolved=["Other Doc"])
        quality = QualityReport(
            source_id="src001", file_name="example.md", status="warning", score=0.8,
            char_count=500, section_count=2, table_count=0, confidence=0.8,
            ocr_used=True, warnings=["OCR was used"],
        )
        provenance = authoring.author(make_result(), quality=quality, references=references)[0].provenance
        flags = provenance.evidence_flags()
        assert flags["references"] is True
        assert flags["extraction_notes"] is True
        assert flags["source"] is True

    def test_unresolved_references_are_capped(self) -> None:
        many = ReferenceSet("src001", "example.md", unresolved=[f"Doc {i}" for i in range(50)])
        provenance = authoring.author(make_result(), references=many)[0].provenance
        assert len(provenance.unresolved_references) == authoring.MAX_UNRESOLVED_CARRIED

    def test_quality_score_supersedes_extractor_confidence(self) -> None:
        quality = QualityReport(
            source_id="src001", file_name="example.md", status="warning", score=0.42,
            char_count=500, section_count=2, table_count=0, confidence=0.9, ocr_used=False,
        )
        provenance = authoring.author(make_result(), quality=quality)[0].provenance
        assert provenance.confidence == 0.42

    def test_writes_into_category_partitioned_paths(self, tmp_path) -> None:
        documents = authoring.author(make_result())
        written = authoring.write(documents, tmp_path)
        assert all("/procedure/" in p or p.startswith(tmp_path.as_posix()) for p in written)
        assert all((tmp_path / d.relative_path).exists() for d in documents)

    def test_dry_run_writes_nothing_but_reports_paths(self, tmp_path) -> None:
        documents = authoring.author(make_result())
        written = authoring.write(documents, tmp_path, dry_run=True)
        assert written
        assert not any((tmp_path / d.relative_path).exists() for d in documents)


class TestChunking:
    def test_carries_the_full_breadcrumb(self, nested_document: KbDocument) -> None:
        chunks = chunking.chunk_document(nested_document)
        paths = {c.heading_path for c in chunks}
        assert "Response Targets" in paths
        assert "Response Targets > Priority Requests" in paths
        assert "Response Targets > Exceptions" in paths

    def test_excludes_prose_metadata_sections(self, meta_document: KbDocument) -> None:
        """A "Source" section in every document would match every query."""
        chunks = chunking.chunk_document(meta_document)
        excluded = {c.heading_path for c in chunks if not c.indexable}
        included = {c.heading_path for c in chunks if c.indexable}

        assert "Scope" in excluded
        assert "Source" in excluded
        assert "Extraction Notes" in excluded
        assert "Conventions" in included

    def test_children_of_a_meta_section_are_also_excluded(self) -> None:
        document = KbDocument(
            title="Doc",
            body="## Source\n\nfrom the export\n\n### Revision\n\nrevision 4 details\n",
            provenance=DocumentProvenance(document_id="d1", source_file="a.md"),
            relative_path="a.md",
        )
        chunks = chunking.chunk_document(document)
        assert all(not c.indexable for c in chunks)

    def test_meta_heading_detection_matches_the_configured_set(self) -> None:
        for heading in META_SECTION_HEADINGS:
            assert chunking.is_meta_heading(heading.title())
        assert not chunking.is_meta_heading("Conventions")

    def test_chunk_ids_are_stable_across_runs(self, nested_document: KbDocument) -> None:
        """Unstable ids would turn every re-run into a full re-index."""
        first = chunking.chunk_document(nested_document)
        second = chunking.chunk_document(nested_document)
        assert [c.raw_chunk_id for c in first] == [c.raw_chunk_id for c in second]

    def test_oversized_sections_split_with_paragraph_overlap(self) -> None:
        paragraphs = "\n\n".join(f"Paragraph {i} with some filler text." * 12 for i in range(12))
        document = KbDocument(
            title="Long",
            body=f"## Long Section\n\n{paragraphs}\n",
            provenance=DocumentProvenance(document_id="d1", source_file="long.md"),
            relative_path="long.md",
        )
        chunks = chunking.chunk_document(document, target_tokens=120)
        assert len(chunks) > 1
        # Every piece keeps the breadcrumb, so no piece loses its context.
        assert all(c.heading_path == "Long Section" for c in chunks)

    def test_unbroken_text_still_splits(self) -> None:
        document = KbDocument(
            title="Wall",
            body="## Wall\n\n" + ("sentence text here. " * 400),
            provenance=DocumentProvenance(document_id="d1", source_file="w.md"),
            relative_path="w.md",
        )
        chunks = chunking.chunk_document(document, target_tokens=100)
        assert len(chunks) > 1

    def test_scope_is_stamped_on_every_chunk(self, nested_document: KbDocument) -> None:
        chunks = chunking.chunk_document(
            nested_document, project_id="p1", collection_id="c1"
        )
        assert all(c.scope["project_id"] == "p1" for c in chunks)
        assert all(c.scope["collection_id"] == "c1" for c in chunks)


class TestSectionTree:
    def test_navigates_parents_and_siblings(self, nested_document: KbDocument) -> None:
        tree = SectionTree(chunking.chunk_document(nested_document))

        assert tree.parent_path("Response Targets > Exceptions") == "Response Targets"
        assert tree.parent_path("Response Targets") is None

        parent = tree.parent_of("Response Targets > Exceptions")
        assert parent and "8 business hours" in parent[0].text

        sibling_paths = {c.heading_path for c in tree.siblings_of("Response Targets > Exceptions")}
        assert "Response Targets > Priority Requests" in sibling_paths

    def test_descendants(self, nested_document: KbDocument) -> None:
        tree = SectionTree(chunking.chunk_document(nested_document))
        descendants = {c.heading_path for c in tree.descendants_of("Response Targets")}
        assert "Response Targets > Priority Requests" in descendants
        assert "Response Targets" not in descendants

    def test_outline_reflects_depth(self, nested_document: KbDocument) -> None:
        tree = SectionTree(chunking.chunk_document(nested_document))
        outline = tree.outline()
        assert "- Response Targets" in outline
        assert "  - Priority Requests" in outline
