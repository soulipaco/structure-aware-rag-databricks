"""Run the complete local validation suite used by GitHub Actions."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(label: str, *arguments: str) -> None:
    """Run one validation command and stop immediately if it fails."""
    command = [sys.executable, *arguments]
    print(f"\n==> {label}\n    {' '.join(command)}", flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def main() -> int:
    run("Ruff", "-m", "ruff", "check", "src", "tests", "scripts")
    run("mypy", "-m", "mypy", "src", "scripts")
    run(
        "tests and coverage",
        "-m",
        "pytest",
        "-q",
        "--cov=structured_kb",
        "--cov-report=term-missing",
    )

    with tempfile.TemporaryDirectory(prefix="structured_kb_build_") as directory:
        run("package build", "-m", "build", "--no-isolation", "--outdir", directory)

    run("dependency check", "-m", "pip", "check")
    run(
        "source compilation",
        "-m",
        "compileall",
        "-q",
        "src",
        "notebooks",
        "pipelines",
        "scripts",
        "tests",
    )
    run("CLI help", "-m", "structured_kb.cli", "--help")
    run("local end-to-end demo", "pipelines/run_local_demo.py")
    print("\nAll validation checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
