from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_bundle_is_demo_scoped_and_requires_existing_endpoints() -> None:
    bundle = (ROOT / "databricks.yml").read_text(encoding="utf-8")

    assert "name: structured-kb-ecfr-demo" in bundle
    assert "embedding_endpoint:\n    description:" in bundle
    assert "vector_endpoint:\n    description:" in bundle
    assert "data/raw/" in bundle
    assert "data/evaluation/**" in bundle
    assert "data/manifests/**" in bundle
    assert "mode: development" in bundle


def test_demo_job_has_ordered_acquire_author_and_index_tasks() -> None:
    job = (ROOT / "resources" / "ecfr_demo.job.yml").read_text(encoding="utf-8")

    expected_order = [
        "task_key: bootstrap_demo_storage",
        "task_key: verify_pinned_ecfr",
        "task_key: extract_and_author",
        "task_key: ingest_index_and_verify",
        "task_key: evaluate_public_retrieval",
    ]
    positions = [job.index(marker) for marker in expected_order]
    assert positions == sorted(positions)
    assert "data_classification: public" in job
    assert "dry_run: \"false\"" in job
    assert "databricks-vectorsearch==0.75" in job
    assert "CREATE CATALOG" not in job


def test_bootstrap_fails_closed_on_identifiers_and_never_creates_catalog() -> None:
    notebook = (ROOT / "notebooks" / "00_bootstrap_public_demo.py").read_text(
        encoding="utf-8"
    )

    assert "re.fullmatch" in notebook
    assert "CREATE SCHEMA IF NOT EXISTS" in notebook
    assert "CREATE VOLUME IF NOT EXISTS" in notebook
    assert "CREATE CATALOG" not in notebook


def test_runbook_requires_plan_and_explains_non_bundle_data_teardown() -> None:
    runbook = (ROOT / "docs" / "databricks_demo_runbook.md").read_text(
        encoding="utf-8"
    )

    assert "databricks bundle validate" in runbook
    assert "databricks bundle plan" in runbook
    assert "databricks bundle destroy" in runbook
    assert "does not delete the schema, tables, or Volume" in runbook
