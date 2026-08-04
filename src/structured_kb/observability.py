"""Run logging and retrieval telemetry.

Two record types, written for two different questions.

:class:`ProcessingLog`
    "What happened during this run, and where did it go wrong?" One record per
    stage event, scoped to a batch.

:class:`RetrievalLog`
    "Why did the system answer that?" One record per query, capturing the
    candidates considered as well as the ones used.

The candidates-versus-used distinction is the one that earns its keep. A log that
records only what was returned cannot tell you whether a bad answer came from a
retrieval miss (nothing relevant was found) or a selection problem (the right
chunk was ranked fourth and the budget cut it off at three). Those have opposite
fixes, and without both lists you are guessing.

Records carry no document text — only ids, scores, and counts — so retrieval
telemetry can be retained and analysed without becoming a second copy of the
corpus under a weaker access policy.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .contracts import RetrievalResult

LOGGER = logging.getLogger(__name__)

LEVELS = ("DEBUG", "INFO", "WARN", "ERROR")

STAGES = (
    "discovery",
    "planning",
    "extraction",
    "quality",
    "references",
    "authoring",
    "chunking",
    "enrichment",
    "indexing",
    "retrieval",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ProcessingLog:
    """One stage event during a pipeline run."""

    log_id: str
    batch_id: str
    project_id: str
    collection_id: str
    stage: str
    level: str
    message: str
    source_id: str | None = None
    document_id: str | None = None
    duration_ms: int | None = None
    created_at: str = field(default_factory=_now)

    def as_row(self) -> dict[str, Any]:
        return dict(vars(self))


@dataclass
class RetrievalLog:
    """One query, with the candidates considered and the ones used."""

    retrieval_id: str
    batch_id: str
    project_id: str
    collection_id: str
    query: str
    status: str
    retrieval_path: str
    top_k: int
    similarity_threshold: float
    #: Every candidate the search returned, before thresholding and budgeting.
    candidates: list[dict[str, Any]] = field(default_factory=list)
    #: The subset actually placed in the prompt.
    included: list[dict[str, Any]] = field(default_factory=list)
    max_similarity: float = 0.0
    context_tokens: int = 0
    expanded: bool = False
    error: str | None = None
    created_at: str = field(default_factory=_now)

    @property
    def dropped_by_budget(self) -> int:
        """Candidates that cleared the threshold but did not fit the budget.

        Persistently non-zero means the budget, not retrieval quality, is the
        limiting factor — a different fix from tuning the threshold.
        """
        above = sum(1 for c in self.candidates if c["similarity"] >= self.similarity_threshold)
        return max(0, above - len(self.included))

    def as_row(self) -> dict[str, Any]:
        row = dict(vars(self))
        row["candidates"] = json.dumps(self.candidates, ensure_ascii=False)
        row["included"] = json.dumps(self.included, ensure_ascii=False)
        row["dropped_by_budget"] = self.dropped_by_budget
        return row


# ---------------------------------------------------------------------------
# Sinks
# ---------------------------------------------------------------------------


@runtime_checkable
class LogSink(Protocol):
    """Where log records go."""

    def write(self, table: str, rows: Sequence[dict[str, Any]]) -> None:
        ...


class MemorySink:
    """Collects records in memory. Used by the local demo and the tests."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {}

    def write(self, table: str, rows: Sequence[dict[str, Any]]) -> None:
        self.tables.setdefault(table, []).extend(dict(r) for r in rows)

    def rows(self, table: str) -> list[dict[str, Any]]:
        return list(self.tables.get(table, []))


class JsonlSink:
    """Appends newline-delimited JSON, one file per table.

    Deliberately append-only: a run's telemetry should not be rewritable by the
    next run.
    """

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)

    def write(self, table: str, rows: Sequence[dict[str, Any]]) -> None:
        if not rows:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.directory / f"{table}.jsonl"
        with target.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


# ---------------------------------------------------------------------------
# Run recorder
# ---------------------------------------------------------------------------


class RunRecorder:
    """Accumulates a run's telemetry and flushes it to a sink.

    Buffering rather than writing per event: a stage emitting one row per
    document would otherwise turn a batch job into thousands of tiny writes.
    """

    PROCESSING_TABLE = "processing_logs"
    RETRIEVAL_TABLE = "retrieval_logs"

    def __init__(
        self,
        *,
        project_id: str,
        collection_id: str,
        sink: LogSink | None = None,
        batch_id: str | None = None,
    ) -> None:
        self.project_id = project_id
        self.collection_id = collection_id
        self.batch_id = batch_id or str(uuid.uuid4())
        self.sink = sink or MemorySink()
        self._processing: list[ProcessingLog] = []
        self._retrieval: list[RetrievalLog] = []

    # -- events ------------------------------------------------------------

    def log(
        self,
        stage: str,
        level: str,
        message: str,
        *,
        source_id: str | None = None,
        document_id: str | None = None,
        duration_ms: int | None = None,
    ) -> ProcessingLog:
        if level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}, got {level!r}")

        record = ProcessingLog(
            log_id=str(uuid.uuid4()),
            batch_id=self.batch_id,
            project_id=self.project_id,
            collection_id=self.collection_id,
            stage=stage,
            level=level,
            message=message,
            source_id=source_id,
            document_id=document_id,
            duration_ms=duration_ms,
        )
        self._processing.append(record)
        LOGGER.log(
            {"DEBUG": logging.DEBUG, "INFO": logging.INFO,
             "WARN": logging.WARNING, "ERROR": logging.ERROR}[level],
            "[%s] %s", stage, message,
        )
        return record

    def log_retrieval(
        self,
        result: RetrievalResult,
        *,
        top_k: int,
        similarity_threshold: float | None = None,
        candidates: Sequence[dict[str, Any]] | None = None,
    ) -> RetrievalLog:
        """Record one query.

        ``candidates`` should be every hit the search returned, before
        thresholding. Passing only the included chunks makes
        :attr:`RetrievalLog.dropped_by_budget` read zero and hides the
        selection-versus-retrieval distinction the log exists to expose.

        ``similarity_threshold`` defaults to the one the result was actually
        judged against, which is resolved per backend and per retrieval path.
        """
        threshold = (
            similarity_threshold if similarity_threshold is not None else result.threshold
        )
        included = [
            {"chunk_id": c.chunk_id, "similarity": round(c.similarity, 4),
             "derivation": c.derivation.value}
            for c in result.chunks
        ]
        record = RetrievalLog(
            retrieval_id=str(uuid.uuid4()),
            batch_id=self.batch_id,
            project_id=self.project_id,
            collection_id=self.collection_id,
            query=result.query,
            status=result.status,
            retrieval_path=result.retrieval_path,
            top_k=top_k,
            similarity_threshold=threshold,
            candidates=[dict(c) for c in (candidates or included)],
            included=included,
            max_similarity=round(result.max_similarity, 4),
            context_tokens=result.token_estimate,
            expanded=any(c.expanded_context for c in result.chunks),
            error=result.error,
        )
        self._retrieval.append(record)
        return record

    # -- flush -------------------------------------------------------------

    def flush(self) -> None:
        if self._processing:
            self.sink.write(self.PROCESSING_TABLE, [r.as_row() for r in self._processing])
            self._processing = []
        if self._retrieval:
            self.sink.write(self.RETRIEVAL_TABLE, [r.as_row() for r in self._retrieval])
            self._retrieval = []

    def __enter__(self) -> RunRecorder:
        return self

    def __exit__(self, *exc_info: object) -> None:
        # Flush on the way out even when the run failed: the records explaining
        # the failure are the ones most worth keeping.
        self.flush()

    # -- reporting ---------------------------------------------------------

    @property
    def pending_processing(self) -> list[ProcessingLog]:
        return list(self._processing)

    @property
    def pending_retrieval(self) -> list[RetrievalLog]:
        return list(self._retrieval)

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for record in self._processing:
            out[record.level] = out.get(record.level, 0) + 1
        return out

    def summary(self) -> str:
        counts = self.counts()
        parts = [f"batch {self.batch_id}"]
        for level in LEVELS:
            if counts.get(level):
                parts.append(f"{counts[level]} {level.lower()}")
        if self._retrieval:
            found = sum(1 for r in self._retrieval if r.status == "found")
            parts.append(f"{found}/{len(self._retrieval)} queries answered")
        return ", ".join(parts)
