"""Extraction: structure preservation across file types, and honest coverage gaps."""

from __future__ import annotations

from pathlib import Path

from structured_kb import quality
from structured_kb.contracts import PlanEntry
from structured_kb.extraction import base as extractors
from structured_kb.extraction.delimited import DelimitedExtractor
from structured_kb.extraction.jsonl import JsonExtractor
from structured_kb.extraction.markdown import MarkdownExtractor


def write(tmp_path: Path, name: str, content: str) -> str:
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target.as_posix()


class TestRegistry:
    def test_registers_the_implemented_extractors(self) -> None:
        assert extractors.available() == {"markdown", "delimited", "json", "ecfr_xml"}

    def test_reports_unimplemented_extractors_rather_than_crashing(self) -> None:
        """The planner may request these; the gap must be visible up front."""
        requested = frozenset({"markdown", "pdf", "spreadsheet"})
        assert extractors.missing(requested) == {"pdf", "spreadsheet"}
        assert extractors.get("pdf") is None

    def test_documented_gaps_match_reality(self) -> None:
        assert not (extractors.NOT_IMPLEMENTED & extractors.available())

    def test_versions_are_reported_for_staleness_checks(self) -> None:
        assert extractors.versions()["markdown"] == MarkdownExtractor.version


class TestMarkdownExtractor:
    def test_builds_breadcrumbs_across_heading_levels(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        path = write(
            tmp_path, "doc.md",
            "# Title\n\n## Alpha\n\nalpha body\n\n### Beta\n\nbeta body\n\n"
            "#### Gamma\n\ngamma body\n",
        )
        result = MarkdownExtractor().extract(path, plan_entry)
        paths = [s.heading_path for s in result.sections]
        assert "Alpha" in paths
        assert "Alpha > Beta" in paths
        assert "Alpha > Beta > Gamma" in paths

    def test_heading_stack_pops_back_out(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        """A shallower heading must not inherit deeper ancestors."""
        path = write(
            tmp_path, "doc.md",
            "## Alpha\n\na\n\n### Deep\n\nd\n\n## Beta\n\nb\n",
        )
        result = MarkdownExtractor().extract(path, plan_entry)
        beta = next(s for s in result.sections if s.title == "Beta")
        assert beta.heading_path == "Beta"

    def test_lifts_pipe_tables_into_structured_rows(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        path = write(
            tmp_path, "doc.md",
            "## Rates\n\n| tier | limit |\n| --- | --- |\n| one | 0 |\n| two | 500 |\n",
        )
        result = MarkdownExtractor().extract(path, plan_entry)
        assert len(result.tables) == 1
        table = result.tables[0]
        assert table.headers == ["tier", "limit"]
        assert table.rows == [["one", "0"], ["two", "500"]]

    def test_prose_containing_pipes_is_not_a_table(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        """A header row without a divider row beneath it is not tabular data."""
        path = write(
            tmp_path, "doc.md",
            "## Notes\n\nUse the | character to separate fields.\n",
        )
        assert MarkdownExtractor().extract(path, plan_entry).tables == []

    def test_strips_source_front_matter(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        path = write(
            tmp_path, "doc.md",
            '---\nowner: "someone"\n---\n\n## Alpha\n\nbody text\n',
        )
        result = MarkdownExtractor().extract(path, plan_entry)
        assert "owner" not in result.text or "owner" not in result.sections[0].content

    def test_empty_file_is_flagged_not_silently_accepted(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        result = MarkdownExtractor().extract(write(tmp_path, "empty.md", "   \n"), plan_entry)
        assert result.confidence == 0.0
        assert "empty" in " ".join(result.warnings)

    def test_unmet_capability_becomes_a_warning(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        """A plan asking for OCR from a text extractor must say so on the result."""
        plan_entry.capabilities.ocr = True
        result = MarkdownExtractor().extract(write(tmp_path, "d.md", "## A\n\nbody"), plan_entry)
        assert any("ocr" in w for w in result.warnings)


class TestDelimitedExtractor:
    def _entry(self, plan_entry: PlanEntry) -> PlanEntry:
        plan_entry.file_type = "delimited"
        plan_entry.file_name = "criteria.csv"
        plan_entry.relative_path = "specifications/criteria.csv"
        return plan_entry

    def test_preserves_the_grid(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        path = write(
            tmp_path, "criteria.csv",
            "section,criterion,weight\n"
            "Greeting,States name,5\nGreeting,Confirms ref,5\n"
            "Closing,Explains follow-up,5\nClosing,Records code,10\n",
        )
        result = DelimitedExtractor().extract(path, self._entry(plan_entry))
        table = result.tables[0]
        assert table.headers == ["section", "criterion", "weight"]
        assert len(table.rows) == 4

    def test_groups_rows_into_sections_by_a_repeated_column(
        self, tmp_path: Path, plan_entry: PlanEntry
    ) -> None:
        """Grouping is what lets retrieval hit one criterion, not the whole sheet."""
        path = write(
            tmp_path, "criteria.csv",
            "section,criterion\n"
            "Greeting,States name\nGreeting,Confirms ref\n"
            "Closing,Explains follow-up\nClosing,Records code\n",
        )
        result = DelimitedExtractor().extract(path, self._entry(plan_entry))
        titles = {s.title for s in result.sections}
        assert titles == {"Greeting", "Closing"}

    def test_does_not_group_on_a_unique_key_column(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        """Every row its own section would be worse than one table."""
        path = write(
            tmp_path, "ids.csv",
            "id,label\n1,a\n2,b\n3,c\n4,d\n5,e\n6,f\n",
        )
        result = DelimitedExtractor().extract(path, self._entry(plan_entry))
        assert len(result.sections) == 1

    def test_detects_tab_separated_files(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        entry = self._entry(plan_entry)
        entry.relative_path = "specifications/data.tsv"
        path = write(tmp_path, "data.tsv", "a\tb\n1\t2\n3\t4\n")
        result = DelimitedExtractor().extract(path, entry)
        assert result.tables[0].headers == ["a", "b"]

    def test_header_only_file_is_flagged(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        path = write(tmp_path, "empty.csv", "a,b,c\n")
        result = DelimitedExtractor().extract(path, self._entry(plan_entry))
        assert "header row only" in " ".join(result.warnings)

    def test_escapes_pipes_so_one_cell_cannot_break_the_table(self) -> None:
        markdown = extractors.to_markdown_table(["a"], [["x|y"]])
        assert r"x\|y" in markdown


class TestJsonExtractor:
    def _entry(self, plan_entry: PlanEntry) -> PlanEntry:
        plan_entry.file_type = "json"
        plan_entry.file_name = "config.json"
        plan_entry.relative_path = "specifications/config.json"
        return plan_entry

    def test_list_of_objects_becomes_a_table(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        path = write(tmp_path, "c.json", '[{"tier": "one", "limit": 0}, {"tier": "two", "limit": 500}]')
        result = JsonExtractor().extract(path, self._entry(plan_entry))
        assert result.tables[0].headers == ["tier", "limit"]
        assert len(result.tables[0].rows) == 2

    def test_nested_object_key_path_becomes_the_breadcrumb(
        self, tmp_path: Path, plan_entry: PlanEntry
    ) -> None:
        path = write(tmp_path, "c.json", '{"defaults": {"max_open": 40}, "limits": {"eur": 500}}')
        result = JsonExtractor().extract(path, self._entry(plan_entry))
        paths = [s.heading_path for s in result.sections]
        assert any(p.endswith("defaults") for p in paths)
        assert any(p.endswith("limits") for p in paths)

    def test_invalid_json_is_reported_not_raised(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        result = JsonExtractor().extract(write(tmp_path, "b.json", "{nope"), self._entry(plan_entry))
        assert result.confidence == 0.0
        assert "invalid JSON" in " ".join(result.warnings)

    def test_unsupported_shape_is_recorded_not_coerced(
        self, tmp_path: Path, plan_entry: PlanEntry
    ) -> None:
        result = JsonExtractor().extract(write(tmp_path, "s.json", '"just a string"'), self._entry(plan_entry))
        assert "unsupported JSON shape" in " ".join(result.warnings)


class TestQualityValidation:
    def test_passes_a_well_structured_document(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        path = write(
            tmp_path, "good.md",
            "## Alpha\n\n" + ("alpha body text. " * 20) + "\n\n## Beta\n\n" + ("beta body. " * 20),
        )
        report = quality.validate(MarkdownExtractor().extract(path, plan_entry))
        assert report.status == "passed"
        assert not report.issues

    def test_fails_a_near_empty_document(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        report = quality.validate(MarkdownExtractor().extract(write(tmp_path, "s.md", "# T\n"), plan_entry))
        assert report.status == "failed"
        assert any("short" in i for i in report.issues)

    def test_warns_on_one_giant_unstructured_section(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        """No headings means chunking has nothing to work with."""
        path = write(tmp_path, "wall.md", "## Only\n\n" + ("word " * 6000))
        report = quality.validate(MarkdownExtractor().extract(path, plan_entry))
        assert any("no heading structure" in w for w in report.warnings)

    def test_coverage_lists_failures(self, tmp_path: Path, plan_entry: PlanEntry) -> None:
        bad = quality.validate(MarkdownExtractor().extract(write(tmp_path, "s.md", "# T\n"), plan_entry))
        summary = quality.coverage([bad])
        assert "Failed documents:" in summary
