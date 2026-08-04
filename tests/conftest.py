"""Shared fixtures.

Everything is synthetic and local: no network, no workspace, no model endpoint.
That is a property of the design, not a compromise in the tests — the
service-dependent parts sit behind protocols with local implementations.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from structured_kb import Settings
from structured_kb.contracts import (
    DocumentProvenance,
    ExtractionCapabilities,
    KbDocument,
    PlanEntry,
)
from structured_kb.demo import SyntheticCorpus


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointing entirely at a temp directory."""
    return Settings(
        landing_root=(tmp_path / "landing").as_posix(),
        extracted_root=(tmp_path / "extracted").as_posix(),
        kb_root=(tmp_path / "kb").as_posix(),
        state_root=(tmp_path / "state").as_posix(),
        project_id="test_project",
        collection_id="test_collection",
    )


@pytest.fixture
def landing(settings: Settings) -> str:
    """A landing zone populated with the synthetic corpus."""
    SyntheticCorpus().materialise(settings.landing_root)
    return settings.landing_root


@pytest.fixture
def plan_entry() -> PlanEntry:
    """A minimal plan entry for driving an extractor directly."""
    return PlanEntry(
        source_id="src001",
        relative_path="procedures/example.md",
        file_name="example.md",
        file_type="markdown",
        category="procedure",
        action="extract",
        extractor="markdown",
        extractor_version="1.1",
        capabilities=ExtractionCapabilities(tables=True),
    )


@pytest.fixture
def nested_document() -> KbDocument:
    """A document with three heading levels and a parent/child dependency.

    The exception in the child section only makes sense together with the
    target in its parent, which is the case flat chunking gets wrong.
    """
    body = (
        "## Response Targets\n\n"
        "Standard requests receive a first response within 8 business hours.\n\n"
        "### Priority Requests\n\n"
        "Priority requests receive a first response within 2 business hours.\n\n"
        "### Exceptions\n\n"
        "Targets are suspended while a request waits on the requester.\n\n"
        "## Escalation\n\n"
        "Tier two may approve spending up to 500 EUR.\n"
    )
    return KbDocument(
        title="Service Levels",
        body=body,
        provenance=DocumentProvenance(
            category="procedure",
            source_file="procedures/service_levels.md",
            source_location="heading:## Response Targets",
            document_id="doc001",
            section_id="sec001",
            extraction_method="markdown@1.1",
            confidence=0.95,
        ),
        relative_path="procedure/service_levels.md",
    )


@pytest.fixture
def meta_document() -> KbDocument:
    """A document using prose-style metadata headings, as a migrated corpus does."""
    body = (
        "## Scope\n\n"
        "This document applies to internal queues only.\n\n"
        "## Source\n\n"
        "Compiled from the configuration export, revision 4.\n\n"
        "## Conventions\n\n"
        "Queue names use lowercase words separated by hyphens.\n\n"
        "## Extraction Notes\n\n"
        "Two rows had no owner recorded and were omitted.\n"
    )
    return KbDocument(
        title="Queue Naming",
        body=body,
        provenance=DocumentProvenance(
            category="reference",
            source_file="reference/queue_naming.md",
            document_id="doc002",
            extraction_method="markdown@1.1",
        ),
        relative_path="reference/queue_naming.md",
    )
