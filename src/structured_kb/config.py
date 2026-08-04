"""Configuration.

Every deployment-specific value is read from the environment with a safe,
obviously-fake default. There are no real catalog, schema, volume, endpoint, or
index names anywhere in this repository — see ``.env.example`` for the full set
of variables and ``docs/architecture.md`` for what each one controls.

The defaults are chosen so that ``run_local_demo.py`` works with no
configuration at all: the local run uses the filesystem and the in-process
index, and never contacts a remote service.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

# ---------------------------------------------------------------------------
# Tunables that are design decisions rather than deployment settings.
# ---------------------------------------------------------------------------

#: Roughly four characters per token. Good enough for budgeting, and it avoids
#: making the whole pipeline depend on a tokenizer package.
CHARS_PER_TOKEN = 4

#: Target chunk size. Large enough to keep a procedure step intact, small
#: enough that a hit is specific rather than a whole page.
TARGET_CHUNK_TOKENS = 700

#: One paragraph of overlap, so a rule split across a boundary is still
#: retrievable from either side.
CHUNK_OVERLAP_PARAGRAPHS = 1

#: Metadata section names that must never be indexed. Documents authored by
#: this pipeline carry provenance in structured metadata, but corpora migrated
#: from an older prose-metadata format still have these as body headings, and
#: they retrieve terribly: every document has a "Source" section, so a query
#: matching one matches all of them.
META_SECTION_HEADINGS = frozenset({"scope", "source", "references", "extraction notes"})


@dataclass
class Settings:
    """Resolved configuration for one pipeline run."""

    # -- storage: the governed landing zone and the authored KB output --------
    landing_root: str = "./data/landing"
    extracted_root: str = "./data/extracted"
    kb_root: str = "./data/knowledge_base"
    state_root: str = "./data/state"

    # -- logical scope -------------------------------------------------------
    project_id: str = "example_project"
    collection_id: str = "example_collection"

    # -- warehouse identifiers (placeholders; override per environment) ------
    catalog: str = "portfolio_catalog"
    schema: str = "knowledge_base"
    volume: str = "raw_documents"

    # -- model endpoints (placeholders; override per environment) ------------
    llm_endpoint: str = "REPLACE_WITH_YOUR_LLM_ENDPOINT"
    embedding_endpoint: str = "REPLACE_WITH_YOUR_EMBEDDING_ENDPOINT"
    vector_endpoint: str = "REPLACE_WITH_YOUR_VECTOR_ENDPOINT"

    # -- behaviour flags -----------------------------------------------------
    #: When false, enrichment uses the deterministic passthrough normalizer and
    #: no model is called. The local demo runs this way.
    llm_enabled: bool = False
    #: Preview mode: compute and report every action, write nothing.
    dry_run: bool = False
    #: Reprocess sources whose content hash and extractor version are unchanged.
    force_reprocess: bool = False

    # -- retrieval -----------------------------------------------------------
    top_k: int = 8
    #: None means "ask the index". Score scales differ between backends, so a
    #: single hard-coded default would be wrong for all but one of them — see
    #: :attr:`structured_kb.indexing.VectorIndex.default_threshold`. Set this
    #: only to override a backend's own calibration.
    similarity_threshold: float | None = None
    max_context_tokens: int = 2000
    #: Widen a hit to its parent section when budget allows.
    expand_hierarchy: bool = True

    # -- credentials ---------------------------------------------------------
    #: Read from the environment only, never written to logs or committed.
    host: str | None = field(default=None, repr=False)
    token: str | None = field(default=None, repr=False)

    # ------------------------------------------------------------------
    # Derived names
    # ------------------------------------------------------------------

    def table(self, name: str) -> str:
        """Fully-qualified table name for the configured catalog/schema."""
        return f"{self.catalog}.{self.schema}.{name}"

    @property
    def index_name(self) -> str:
        """Per-collection index name.

        One index per collection rather than one shared index: it keeps
        deletion cheap (drop the index, not a filtered delete) and makes
        cross-collection leakage a structural impossibility rather than a
        filter that somebody has to remember to apply.
        """
        safe = self.collection_id.replace("-", "_")
        return f"{self.catalog}.{self.schema}.kb_index_{safe}"

    @property
    def volume_uri(self) -> str:
        return f"/Volumes/{self.catalog}/{self.schema}/{self.volume}"

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    @classmethod
    def from_env(cls, *, env_file: str | Path = ".env", **overrides: object) -> Settings:
        """Build settings from ``KB_*`` environment variables.

        Precedence, highest first: explicit keyword overrides, the process
        environment, ``env_file`` if it exists, then the dataclass defaults.

        The real environment deliberately wins over the file, so a value exported
        in a shell or injected by a job runner is never silently overridden by a
        stale local ``.env``.
        """
        file_values = _read_env_file(env_file)

        env_map = {
            "landing_root": "KB_LANDING_ROOT",
            "extracted_root": "KB_EXTRACTED_ROOT",
            "kb_root": "KB_OUTPUT_ROOT",
            "state_root": "KB_STATE_ROOT",
            "project_id": "KB_PROJECT_ID",
            "collection_id": "KB_COLLECTION_ID",
            "catalog": "KB_CATALOG",
            "schema": "KB_SCHEMA",
            "volume": "KB_VOLUME",
            "llm_endpoint": "KB_LLM_ENDPOINT",
            "embedding_endpoint": "KB_EMBEDDING_ENDPOINT",
            "vector_endpoint": "KB_VECTOR_ENDPOINT",
            "llm_enabled": "KB_LLM_ENABLED",
            "dry_run": "KB_DRY_RUN",
            "force_reprocess": "KB_FORCE_REPROCESS",
            "top_k": "KB_TOP_K",
            "similarity_threshold": "KB_SIMILARITY_THRESHOLD",
            "max_context_tokens": "KB_MAX_CONTEXT_TOKENS",
            "expand_hierarchy": "KB_EXPAND_HIERARCHY",
            "host": "DATABRICKS_HOST",
            "token": "DATABRICKS_TOKEN",
        }
        types = {f.name: f.type for f in fields(cls)}
        kwargs: dict[str, object] = {}

        for name, env_var in env_map.items():
            raw = os.environ.get(env_var) or file_values.get(env_var)
            if raw is None or raw == "":
                continue
            kwargs[name] = _coerce(raw, types[name])

        kwargs.update(overrides)
        unknown = kwargs.keys() - types.keys()
        if unknown:
            names = ", ".join(sorted(unknown))
            raise TypeError(f"unexpected setting override(s): {names}")

        settings = cls()
        for name, value in kwargs.items():
            setattr(settings, name, value)
        return settings

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate(self, *, require_remote: bool = False) -> list[str]:
        """Return a list of configuration problems; empty means valid.

        ``require_remote`` additionally checks the settings that only matter
        when talking to a real workspace, so a local run is not blocked by
        missing endpoint names it will never use.
        """
        problems: list[str] = []

        if self.top_k < 1:
            problems.append("top_k must be at least 1")
        if self.similarity_threshold is not None and not 0.0 <= self.similarity_threshold <= 1.0:
            problems.append("similarity_threshold must be between 0.0 and 1.0, or unset")
        if self.max_context_tokens < 100:
            problems.append("max_context_tokens must be at least 100")
        if not self.project_id or not self.collection_id:
            problems.append("project_id and collection_id are both required")

        if self.llm_enabled and _is_placeholder(self.llm_endpoint):
            problems.append(
                "llm_enabled is true but llm_endpoint is still a placeholder — "
                "set KB_LLM_ENDPOINT or leave KB_LLM_ENABLED unset"
            )

        if require_remote:
            for name, value in (
                ("llm_endpoint", self.llm_endpoint),
                ("embedding_endpoint", self.embedding_endpoint),
                ("vector_endpoint", self.vector_endpoint),
            ):
                if _is_placeholder(value):
                    problems.append(f"{name} is still a placeholder value")
            if not self.host:
                problems.append("DATABRICKS_HOST is not set")
            if not self.token:
                problems.append("DATABRICKS_TOKEN is not set")

        return problems

    def ensure_dirs(self) -> None:
        for path in (self.extracted_root, self.kb_root, self.state_root):
            Path(path).mkdir(parents=True, exist_ok=True)

    def redacted(self) -> dict[str, object]:
        """Settings safe to print or log — credentials replaced by a marker."""
        out: dict[str, object] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name in ("host", "token"):
                out[f.name] = "<set>" if value else "<unset>"
            else:
                out[f.name] = value
        return out


def _read_env_file(path: str | Path) -> dict[str, str]:
    """Parse a ``KEY=value`` file, or return empty if it is absent.

    Written out rather than taking a dependency on python-dotenv, so the core
    package stays dependency-free. Handles comments, blank lines, ``export``
    prefixes, and surrounding quotes — which is the whole of what a settings file
    needs. It deliberately does no interpolation: a ``$`` in a token is a literal
    character, not a variable reference.
    """
    target = Path(path)
    if not target.is_file():
        return {}

    values: dict[str, str] = {}
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        if stripped.startswith("export "):
            stripped = stripped[len("export "):].lstrip()

        key, _, value = stripped.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value

    return values


def _coerce(raw: str, target: object) -> object:
    """Convert an environment string to the field's declared type."""
    text = str(target)
    if "bool" in text:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if "int" in text:
        return int(raw)
    if "float" in text:
        return float(raw)
    return raw


def _is_placeholder(value: str) -> bool:
    return not value or value.startswith("REPLACE_WITH_")
