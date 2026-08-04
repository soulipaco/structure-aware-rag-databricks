"""Settings loading from a .env file.

Precedence is the thing worth pinning down: a value exported in a shell or
injected by a job runner must never be silently overridden by a stale local file.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from structured_kb.config import Settings, _read_env_file


class TestEnvFileParsing:
    def test_absent_file_is_empty_not_an_error(self, tmp_path: Path) -> None:
        assert _read_env_file(tmp_path / "nope.env") == {}

    def test_parses_comments_blanks_quotes_and_export(self, tmp_path: Path) -> None:
        target = tmp_path / ".env"
        target.write_text(
            "# a comment\n"
            "\n"
            "KB_PROJECT_ID=plain\n"
            'KB_CATALOG="double quoted"\n'
            "KB_SCHEMA='single quoted'\n"
            "export KB_VOLUME=exported\n"
            "  KB_TOP_K = 5  \n"
            "MALFORMED_NO_EQUALS\n",
            encoding="utf-8",
        )
        values = _read_env_file(target)

        assert values["KB_PROJECT_ID"] == "plain"
        assert values["KB_CATALOG"] == "double quoted"
        assert values["KB_SCHEMA"] == "single quoted"
        assert values["KB_VOLUME"] == "exported"
        assert values["KB_TOP_K"] == "5"
        assert "MALFORMED_NO_EQUALS" not in values

    def test_no_interpolation(self, tmp_path: Path) -> None:
        """A $ in a token is a literal character, not a variable reference."""
        target = tmp_path / ".env"
        target.write_text("DATABRICKS_TOKEN=abc$HOME$def\n", encoding="utf-8")
        assert _read_env_file(target)["DATABRICKS_TOKEN"] == "abc$HOME$def"

    def test_empty_value_is_preserved_as_empty(self, tmp_path: Path) -> None:
        target = tmp_path / ".env"
        target.write_text("KB_LLM_ENDPOINT=\n", encoding="utf-8")
        assert _read_env_file(target)["KB_LLM_ENDPOINT"] == ""


class TestPrecedence:
    def test_file_values_are_applied(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        target = tmp_path / ".env"
        target.write_text("KB_PROJECT_ID=from_file\nKB_TOP_K=3\n", encoding="utf-8")
        monkeypatch.delenv("KB_PROJECT_ID", raising=False)
        monkeypatch.delenv("KB_TOP_K", raising=False)

        settings = Settings.from_env(env_file=target)
        assert settings.project_id == "from_file"
        assert settings.top_k == 3

    def test_real_environment_beats_the_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A stale .env must not override a value the job runner injected."""
        target = tmp_path / ".env"
        target.write_text("KB_PROJECT_ID=from_file\n", encoding="utf-8")
        monkeypatch.setenv("KB_PROJECT_ID", "from_environment")

        assert Settings.from_env(env_file=target).project_id == "from_environment"

    def test_explicit_override_beats_everything(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = tmp_path / ".env"
        target.write_text("KB_PROJECT_ID=from_file\n", encoding="utf-8")
        monkeypatch.setenv("KB_PROJECT_ID", "from_environment")

        assert Settings.from_env(env_file=target, project_id="explicit").project_id == "explicit"

    def test_defaults_apply_when_nothing_is_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in list(os.environ):
            if name.startswith("KB_"):
                monkeypatch.delenv(name, raising=False)

        settings = Settings.from_env(env_file=tmp_path / "absent.env")
        assert settings.project_id == "example_project"
        assert settings.similarity_threshold is None

    def test_token_from_a_file_is_still_redacted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        target = tmp_path / ".env"
        target.write_text("DATABRICKS_TOKEN=must-not-appear\n", encoding="utf-8")
        monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)

        settings = Settings.from_env(env_file=target)
        assert settings.token == "must-not-appear"
        assert "must-not-appear" not in str(settings.redacted())
        assert "must-not-appear" not in repr(settings)
