"""Command-line entry points.

Four subcommands, matching the four things you actually want to do from a shell:

``demo``      run the full pipeline on the synthetic corpus
``discover``  catalogue a landing zone and print the plan, writing nothing
``config``    resolve settings from the environment and validate them
``query``     build an index from a landing zone and query it

``discover`` is the useful one in a real environment: it answers "what would this
run do?" without spending compute or touching a table.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from . import discovery, pipeline, planning
from .config import Settings
from .extraction import base as extractors
from .indexing import InMemoryTableStore, LocalVectorIndex
from .retrieval import RetrievalScope, Retriever, assemble_context


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="structured-kb", description=__doc__)
    parser.add_argument("--verbose", action="store_true", help="enable info logging")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("demo", help="run the pipeline on the synthetic corpus")

    discover_parser = subparsers.add_parser(
        "discover", help="catalogue a landing zone and print the plan (read-only)"
    )
    discover_parser.add_argument("landing_root")
    discover_parser.add_argument(
        "--mode", default="full", choices=planning.MODES, help="planning mode"
    )

    subparsers.add_parser("config", help="resolve and validate settings from the environment")

    query_parser = subparsers.add_parser(
        "query", help="index a landing zone and run one query against it"
    )
    query_parser.add_argument("landing_root")
    query_parser.add_argument("query")
    query_parser.add_argument("--top-k", type=int, default=None)

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="  %(levelname)-5s %(name)s: %(message)s",
    )

    return {
        "demo": _demo,
        "discover": lambda: _discover(args),
        "config": _config,
        "query": lambda: _query(args),
    }[args.command]()


def _demo() -> int:
    # Imported here so the demo's temp-directory handling stays in one place.
    demo_script = Path(__file__).resolve().parents[2] / "pipelines" / "run_local_demo.py"
    if not demo_script.exists():
        print(
            "The demo script is only available in a source checkout "
            f"(expected at {demo_script}).",
            file=sys.stderr,
        )
        return 1

    import runpy

    sys.argv = [str(demo_script)]
    runpy.run_path(str(demo_script), run_name="__main__")
    return 0


def _discover(args: argparse.Namespace) -> int:
    root = Path(args.landing_root)
    if not root.exists():
        print(f"Landing zone not found: {root}", file=sys.stderr)
        return 1

    manifest = discovery.discover(root)
    print(discovery.summarise(manifest))

    plan = planning.plan(
        manifest, mode=args.mode, extractor_versions=extractors.versions()
    )
    print()
    print(planning.explain(plan))

    unavailable = extractors.missing(frozenset(p.extractor for p in plan if p.extractor))
    if unavailable:
        print()
        print(
            "No extractor registered for: "
            + ", ".join(sorted(unavailable))
            + " — those files would not be processed."
        )
    return 0


def _config() -> int:
    settings = Settings.from_env()
    print("Resolved settings:")
    for key, value in sorted(settings.redacted().items()):
        print(f"  {key:<24} {value!r}")

    problems = settings.validate()
    print()
    if problems:
        print(f"{len(problems)} problem(s):")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    print("Local configuration is valid.")
    remote = settings.validate(require_remote=True)
    if remote:
        print()
        print("Not ready for a remote run:")
        for problem in remote:
            print(f"  - {problem}")
    else:
        print("Remote configuration is also complete.")
    return 0


def _query(args: argparse.Namespace) -> int:
    settings = Settings.from_env(landing_root=args.landing_root)
    store = InMemoryTableStore()
    index = LocalVectorIndex(settings.index_name)

    report = pipeline.run(settings, store=store, index=index)
    print(report.summary())

    retriever = Retriever(
        index=index,
        settings=settings,
        rows=store.read(settings.table(pipeline.CHUNKS_TABLE)),
    )
    result = retriever.retrieve(
        args.query,
        RetrievalScope(
            project_id=settings.project_id, collection_id=settings.collection_id
        ),
        top_k=args.top_k,
    )

    print()
    print(assemble_context(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
