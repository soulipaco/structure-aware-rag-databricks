"""Stage 7 — indexing.

The pipeline writes chunks to a table and syncs a vector index from it. Both
sit behind protocols, with a working in-process implementation and a Databricks
adapter.

Three decisions worth explaining.

**The index syncs from a table, not from the pipeline.** The table is the source
of truth; the index is a derived, disposable projection. Rebuilding an index is
then a routine operation rather than a re-run of every model call, and the
lineage question "why is this in the index?" is answerable with a table query.

**Only indexable chunks are embedded.** Provenance/meta chunks and chunks that
failed the groundedness gate stay in the table with ``indexable=False``. The
audit trail is complete; the search space is not polluted.

**``retrieval_text`` is the embedded column, not ``evidence_text``.** Embedding
the breadcrumb-prefixed text is what makes a context-free sentence findable. The
distinction is load-bearing enough that :meth:`VectorIndex.embedded_column`
exists so an existing index can be checked against it — an index built against
the wrong column returns plausible, quietly worse results, and the only way to
fix it is to recreate it.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol, runtime_checkable

from .contracts import KnowledgeChunk

LOGGER = logging.getLogger(__name__)

#: The column whose text is embedded. Changing this invalidates every index.
EMBEDDED_COLUMN = "retrieval_text"

#: Columns synced to the index. Everything here is filterable or returnable at
#: query time; anything omitted requires a table join to recover.
COLUMNS_TO_SYNC = (
    "chunk_id",
    "document_id",
    "title",
    "evidence_text",
    "retrieval_text",
    "heading_path",
    "derivation",
    "groundedness",
    "evidence_present",
    "source_ref_json",
    "confidence",
    "keywords_json",
    "example_questions_json",
    "project_id",
    "collection_id",
    "category",
    "chunk_order",
    "indexable",
)

_WORD = re.compile(r"[a-z0-9]{2,}")


# ---------------------------------------------------------------------------
# Table store
# ---------------------------------------------------------------------------


@runtime_checkable
class TableStore(Protocol):
    """Where knowledge chunks are persisted."""

    def merge(self, table: str, rows: Sequence[Mapping[str, Any]], *, key: str) -> dict[str, int]:
        """Upsert ``rows`` by ``key``; returns counts of inserted/updated/unchanged."""
        ...

    def read(self, table: str) -> list[dict[str, Any]]:
        ...

    def delete_missing(
        self,
        table: str,
        *,
        key: str,
        active_keys: set[str],
        filters: Mapping[str, Any],
    ) -> int:
        """Delete scoped rows whose key is absent from a complete replacement set."""
        ...


class InMemoryTableStore:
    """Dict-backed store implementing merge-by-key semantics.

    Mirrors the upsert behaviour of a Delta ``MERGE``: a row whose content hash
    is unchanged is left alone rather than rewritten. That is what makes
    re-running the pipeline cheap and what keeps a change-feed-driven index from
    re-embedding an entire unchanged corpus.
    """

    def __init__(self) -> None:
        self._tables: dict[str, dict[str, dict[str, Any]]] = {}

    def merge(
        self, table: str, rows: Sequence[Mapping[str, Any]], *, key: str
    ) -> dict[str, int]:
        target = self._tables.setdefault(table, {})
        stats = {"inserted": 0, "updated": 0, "unchanged": 0}

        for row in rows:
            row_key = str(row[key])
            existing = target.get(row_key)
            if existing is None:
                target[row_key] = dict(row)
                stats["inserted"] += 1
            elif existing.get("content_hash") != row.get("content_hash"):
                target[row_key] = dict(row)
                stats["updated"] += 1
            else:
                stats["unchanged"] += 1

        LOGGER.info(
            "Merged into %s: %d inserted, %d updated, %d unchanged",
            table, stats["inserted"], stats["updated"], stats["unchanged"],
        )
        return stats

    def read(self, table: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self._tables.get(table, {}).values()]

    def count(self, table: str) -> int:
        return len(self._tables.get(table, {}))

    def delete_missing(
        self,
        table: str,
        *,
        key: str,
        active_keys: set[str],
        filters: Mapping[str, Any],
    ) -> int:
        target = self._tables.get(table, {})
        stale = [
            row_key
            for row_key, row in target.items()
            if _matches(row, filters) and str(row.get(key, "")) not in active_keys
        ]
        for row_key in stale:
            del target[row_key]
        return len(stale)


# ---------------------------------------------------------------------------
# Vector index
# ---------------------------------------------------------------------------


@dataclass
class SearchHit:
    """One result from a vector or keyword search."""

    row: dict[str, Any]
    score: float


@runtime_checkable
class VectorIndex(Protocol):
    """What retrieval needs from a search index."""

    name: str

    @property
    def exists(self) -> bool:
        ...

    @property
    def default_threshold(self) -> float:
        """The lowest score this backend considers a real match.

        Score scales are not comparable across backends: embedding cosine
        similarity puts a good match near 0.8, while TF-IDF cosine on a short
        query rarely exceeds 0.4. A threshold hard-coded in the retrieval layer
        is therefore wrong for every backend but the one it was tuned against —
        it silently returns noise on one and nothing at all on another.

        Each backend declares its own, and retrieval asks.
        """
        ...

    def embedded_column(self) -> str | None:
        """The column this index embeds, or None if unknown.

        Used to detect an index built against the wrong column, which is
        otherwise invisible: results still come back, just worse.
        """
        ...

    def sync(self, rows: Sequence[Mapping[str, Any]]) -> int:
        """Make the index reflect ``rows``; returns the number indexed."""
        ...

    def search(
        self,
        query: str,
        *,
        top_k: int,
        filters: Mapping[str, Any] | None = None,
    ) -> list[SearchHit]:
        ...


class LocalVectorIndex:
    """In-process index over TF-IDF cosine similarity.

    Not a production retrieval engine, and not pretending to be one: no
    embeddings, no ANN, no semantic generalisation beyond shared vocabulary.
    What it does provide is a real, deterministic implementation of the
    :class:`VectorIndex` contract, which means the retrieval logic above it —
    filtering, thresholds, hierarchical expansion, budgeting, provenance — is
    fully exercised by tests with no service dependency.

    Swap in :class:`DatabricksVectorIndex` and the layers above are unchanged.
    """

    #: Calibrated against the synthetic corpus: in-scope queries score 0.19-0.67
    #: while out-of-scope queries top out around 0.14, so this sits in the gap.
    #: It is well below an embedding backend's threshold because TF-IDF cosine on
    #: a short query is numerically much smaller, not because matches are worse.
    DEFAULT_THRESHOLD = 0.15

    def __init__(self, name: str = "local_index") -> None:
        self.name = name
        self._rows: list[dict[str, Any]] = []
        self._term_frequencies: list[Counter[str]] = []
        self._document_frequency: Counter[str] = Counter()

    @property
    def exists(self) -> bool:
        return bool(self._rows)

    @property
    def default_threshold(self) -> float:
        return self.DEFAULT_THRESHOLD

    def embedded_column(self) -> str | None:
        return EMBEDDED_COLUMN

    def sync(self, rows: Sequence[Mapping[str, Any]]) -> int:
        """Rebuild the index from ``rows``, skipping non-indexable ones."""
        self._rows = [dict(r) for r in rows if r.get("indexable", True)]
        self._term_frequencies = [
            Counter(_tokenise(str(row.get(EMBEDDED_COLUMN, "")))) for row in self._rows
        ]
        self._document_frequency = Counter()
        for counts in self._term_frequencies:
            self._document_frequency.update(counts.keys())

        skipped = len(rows) - len(self._rows)
        LOGGER.info(
            "Index %s synced: %d row(s) indexed, %d skipped as non-indexable",
            self.name, len(self._rows), skipped,
        )
        return len(self._rows)

    def search(
        self,
        query: str,
        *,
        top_k: int,
        filters: Mapping[str, Any] | None = None,
    ) -> list[SearchHit]:
        if not self._rows:
            return []

        query_counts = Counter(_tokenise(query))
        if not query_counts:
            return []

        total = len(self._rows)
        query_vector = {
            term: (1 + math.log(count)) * self._idf(term, total)
            for term, count in query_counts.items()
        }
        query_norm = math.sqrt(sum(w * w for w in query_vector.values()))
        if query_norm == 0:
            return []

        hits: list[SearchHit] = []
        for index, row in enumerate(self._rows):
            if not _matches(row, filters):
                continue
            score = self._cosine(index, query_vector, query_norm, total)
            if score > 0:
                hits.append(SearchHit(row=dict(row), score=score))

        hits.sort(key=lambda h: (-h.score, str(h.row.get("chunk_id", ""))))
        return hits[:top_k]

    # -- scoring -----------------------------------------------------------

    def _idf(self, term: str, total: int) -> float:
        """Smoothed inverse document frequency.

        The +1 terms keep a term appearing in every document from collapsing to
        zero weight and avoid a divide-by-zero on unseen terms.
        """
        return math.log((total + 1) / (self._document_frequency.get(term, 0) + 1)) + 1.0

    def _cosine(
        self, index: int, query_vector: Mapping[str, float], query_norm: float, total: int
    ) -> float:
        counts = self._term_frequencies[index]
        if not counts:
            return 0.0

        document_vector = {
            term: (1 + math.log(count)) * self._idf(term, total)
            for term, count in counts.items()
        }
        document_norm = math.sqrt(sum(w * w for w in document_vector.values()))
        if document_norm == 0:
            return 0.0

        dot = sum(weight * document_vector.get(term, 0.0) for term, weight in query_vector.items())
        return dot / (query_norm * document_norm)


class DatabricksVectorIndex:
    """Adapter for a Databricks Vector Search delta-sync index.

    Environment-dependent by design: it needs a workspace, an endpoint, and the
    ``databricks-vectorsearch`` package. Every method degrades rather than
    raising, so a job running without the package logs a warning and falls back
    to keyword retrieval instead of failing.

    Response parsing and readiness behavior are unit tested; the complete
    adapter path has also been smoke-tested against an isolated public-data
    workspace. :meth:`describe` lets each deployment verify its own live index
    configuration before trusting results.
    """

    name: str

    #: Embedding cosine similarity. A good semantic match on a normalised
    #: embedding endpoint typically lands well above this.
    DEFAULT_THRESHOLD = 0.70

    def __init__(
        self,
        index_name: str,
        *,
        endpoint: str,
        source_table: str,
        embedding_endpoint: str,
        primary_key: str = "chunk_id",
    ) -> None:
        self.name = index_name
        self.endpoint = endpoint
        self.source_table = source_table
        self.embedding_endpoint = embedding_endpoint
        self.primary_key = primary_key
        self._client: Any = None
        self._index: Any = None

    # -- client ------------------------------------------------------------

    def _connect(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from databricks.vector_search.client import VectorSearchClient
        except ImportError:
            LOGGER.warning(
                "databricks-vectorsearch is not installed — vector retrieval unavailable"
            )
            return None
        self._client = VectorSearchClient(disable_notice=True)
        return self._client

    def _get_index(self) -> Any:
        if self._index is not None:
            return self._index
        client = self._connect()
        if client is None:
            return None
        try:
            self._index = client.get_index(index_name=self.name)
        except Exception as exc:
            LOGGER.info("Index %s not found: %s", self.name, exc)
            self._index = None
        return self._index

    @property
    def exists(self) -> bool:
        return self._get_index() is not None

    @property
    def default_threshold(self) -> float:
        return self.DEFAULT_THRESHOLD

    def embedded_column(self) -> str | None:
        """Read the embedded column from the live index configuration."""
        index = self._get_index()
        if index is None:
            return None
        try:
            spec = index.describe().get("delta_sync_index_spec", {})
            return spec.get("embedding_source_columns", [{}])[0].get("name")
        except Exception:
            return None

    def describe(self) -> dict[str, Any]:
        index = self._get_index()
        if index is None:
            return {"exists": False, "name": self.name}
        try:
            return {"exists": True, "name": self.name, **index.describe()}
        except Exception as exc:
            return {"exists": True, "name": self.name, "describe_error": str(exc)}

    # -- lifecycle ---------------------------------------------------------

    def needs_recreate(self) -> bool:
        """True when an existing index embeds the wrong column.

        The embedded column is immutable once an index exists, so a mismatch
        cannot be patched — it has to be recreated. Detecting it explicitly
        prevents a half-upgraded index from serving silently degraded results.
        """
        current = self.embedded_column()
        return current is not None and current != EMBEDDED_COLUMN

    def create_or_sync(self, *, force_recreate: bool = False) -> str:
        """Create the delta-sync index or trigger a sync. Returns the action taken."""
        client = self._connect()
        if client is None:
            return "unavailable"

        if self.exists and (force_recreate or self.needs_recreate()):
            LOGGER.info(
                "Recreating %s (force=%s, embedded column=%s)",
                self.name, force_recreate, self.embedded_column(),
            )
            try:
                client.delete_index(index_name=self.name)
            except Exception as exc:
                LOGGER.warning("Could not delete %s: %s", self.name, exc)
            self._index = None

        if self.exists:
            self._get_index().sync()
            return "synced"

        client.create_delta_sync_index(
            endpoint_name=self.endpoint,
            index_name=self.name,
            source_table_name=self.source_table,
            pipeline_type="TRIGGERED",
            primary_key=self.primary_key,
            embedding_source_column=EMBEDDED_COLUMN,
            embedding_model_endpoint_name=self.embedding_endpoint,
            columns_to_sync=list(COLUMNS_TO_SYNC),
        )
        self._index = None
        return "created"

    def wait_until_ready(self, *, timeout_seconds: int = 900) -> None:
        """Wait until the index is online and its triggered update is complete."""
        index = self._get_index()
        if index is None:
            raise RuntimeError(f"Vector Search index is unavailable: {self.name}")
        index.wait_until_ready(
            verbose=True,
            timeout=timedelta(seconds=timeout_seconds),
            wait_for_updates=True,
        )

    def sync(self, rows: Sequence[Mapping[str, Any]]) -> int:
        """Trigger a sync from the source table.

        ``rows`` is ignored: a delta-sync index reads its source table directly,
        which is exactly the property that keeps the table authoritative.
        """
        action = self.create_or_sync()
        return len(rows) if action in ("created", "synced") else 0

    # -- query -------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        top_k: int,
        filters: Mapping[str, Any] | None = None,
    ) -> list[SearchHit]:
        index = self._get_index()
        if index is None:
            return []

        try:
            response = index.similarity_search(
                query_text=query,
                columns=list(COLUMNS_TO_SYNC),
                num_results=top_k,
                filters=dict(filters or {}),
            )
        except Exception as exc:
            LOGGER.warning("Vector search failed on %s: %s", self.name, exc)
            return []

        columns = [c["name"] for c in response.get("manifest", {}).get("columns", [])]
        hits: list[SearchHit] = []
        for values in response.get("result", {}).get("data_array", []):
            # Current APIs include ``score`` in the manifest; older responses
            # appended it after the declared columns. Support both forms.
            if "score" in columns:
                score_index = columns.index("score")
                score = float(values[score_index])
                row = {
                    name: value
                    for name, value in zip(columns, values, strict=False)
                    if name != "score"
                }
            else:
                row = dict(zip(columns, values, strict=False))
                score = float(values[-1]) if len(values) > len(columns) else 0.0
            hits.append(SearchHit(row=row, score=score))
        return hits


# ---------------------------------------------------------------------------
# Write path
# ---------------------------------------------------------------------------


@dataclass
class IndexingReport:
    """Outcome of one write-and-sync cycle."""

    table: str
    index_name: str
    rows_written: int
    rows_indexable: int
    merge_stats: dict[str, int] = field(default_factory=dict)
    rows_indexed: int = 0
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            f"Table {self.table}: {self.rows_written} row(s) merged "
            f"({self.merge_stats.get('inserted', 0)} inserted, "
            f"{self.merge_stats.get('updated', 0)} updated, "
            f"{self.merge_stats.get('unchanged', 0)} unchanged, "
            f"{self.merge_stats.get('deleted', 0)} deleted)",
            f"Index {self.index_name}: {self.rows_indexed} of "
            f"{self.rows_indexable} indexable row(s) synced",
        ]
        for warning in self.warnings:
            lines.append(f"  [warn] {warning}")
        return "\n".join(lines)


def write_and_sync(
    chunks: Sequence[KnowledgeChunk],
    *,
    store: TableStore,
    index: VectorIndex,
    table: str,
    scope: Mapping[str, Any] | None = None,
    replace_document_ids: set[str] | None = None,
) -> IndexingReport:
    """Merge chunks into the table, then sync the index from them."""
    rows = [
        dict(chunk.to_index_row(), content_hash=chunk.content_hash) for chunk in chunks
    ]
    merge_stats = store.merge(table, rows, key="chunk_id")

    deleted = 0
    if scope and replace_document_ids:
        for document_id in replace_document_ids:
            active = {
                str(row["chunk_id"])
                for row in rows
                if str(row.get("document_id", "")) == document_id
            }
            deleted += store.delete_missing(
                table,
                key="chunk_id",
                active_keys=active,
                filters={**scope, "document_id": document_id},
            )
    merge_stats["deleted"] = deleted

    stored_rows = store.read(table)
    scoped_rows = [row for row in stored_rows if _matches(row, scope)]
    indexable = [row for row in scoped_rows if row.get("indexable")]

    report = IndexingReport(
        table=table,
        index_name=index.name,
        rows_written=len(rows),
        rows_indexable=len(indexable),
        merge_stats=merge_stats,
    )

    embedded = index.embedded_column()
    if embedded is not None and embedded != EMBEDDED_COLUMN:
        report.warnings.append(
            f"index embeds {embedded!r}, expected {EMBEDDED_COLUMN!r} — "
            "recreate the index; results will be silently degraded otherwise"
        )

    if not rows and not replace_document_ids:
        report.warnings.append("no changed chunks — index left unchanged")
        return report

    if not indexable:
        report.warnings.append("no indexable chunks — index left unchanged")
        return report

    report.rows_indexed = index.sync(indexable)
    return report


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tokenise(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _matches(row: Mapping[str, Any], filters: Mapping[str, Any] | None) -> bool:
    """Apply equality and list-membership filters, as a vector index would.

    Deliberately limited to the operators a real vector index supports, so
    retrieval code written against the local index cannot come to depend on
    predicates that will not exist in production.
    """
    if not filters:
        return True
    for key, expected in filters.items():
        actual = row.get(key)
        if isinstance(expected, (list, tuple, set)):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


def indexable_rows(chunks: Iterable[KnowledgeChunk]) -> list[dict[str, Any]]:
    """Index rows for chunks that passed the groundedness gate."""
    return [c.to_index_row() for c in chunks if c.indexable]
