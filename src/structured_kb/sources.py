"""Upstream source connectors — the landing-zone boundary.

A connector's only job is to place files into the governed landing zone and
report what it placed. It does not parse, classify, or transform: everything
downstream reads the landing zone, never the upstream system.

That boundary is the point. It means the pipeline has one input contract
regardless of where documents come from, it means re-processing never re-hits an
upstream API, and it means the audit question "what exactly was processed?" is
answered by a directory and a manifest rather than by an external system's
current state.

Implemented here:

:class:`LocalDirectorySource`
    Copies from a local directory. Real, tested, and what the demo uses.

Documented but not implemented — a real connector needs credentials, delta
tokens, and throttling behaviour that cannot be demonstrated honestly without a
tenant to talk to. :class:`SourceConnector` defines the contract they would
satisfy, and :class:`ManualUploadSource` covers the common case where transfer
happens out of band. See ``docs/roadmap.md``.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, runtime_checkable

LOGGER = logging.getLogger(__name__)


@dataclass
class TransferRecord:
    """One file placed into the landing zone."""

    relative_path: str
    size_bytes: int
    action: str                       # "copied" | "skipped_unchanged" | "failed"
    reason: str = ""


@dataclass
class TransferReport:
    """Outcome of one transfer into the landing zone."""

    connector: str
    landing_root: str
    started_at: str
    records: list[TransferRecord] = field(default_factory=list)
    #: Opaque marker a connector may return to resume an incremental transfer.
    cursor: str | None = None

    @property
    def copied(self) -> int:
        return sum(1 for r in self.records if r.action == "copied")

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.records if r.action == "skipped_unchanged")

    @property
    def failed(self) -> list[TransferRecord]:
        return [r for r in self.records if r.action == "failed"]

    def summary(self) -> str:
        lines = [
            f"{self.connector} -> {self.landing_root}",
            f"  copied {self.copied}, skipped {self.skipped}, failed {len(self.failed)}",
        ]
        for record in self.failed[:10]:
            lines.append(f"  [failed] {record.relative_path}: {record.reason}")
        return "\n".join(lines)


@runtime_checkable
class SourceConnector(Protocol):
    """Contract every connector satisfies."""

    name: str

    def transfer(
        self,
        landing_root: str | Path,
        *,
        since_cursor: str | None = None,
        dry_run: bool = False,
    ) -> TransferReport:
        """Place files into ``landing_root``.

        Args:
            landing_root: Destination directory.
            since_cursor: Marker from a prior report, for incremental transfer.
            dry_run: Report what would be transferred without writing.
        """
        ...


class LocalDirectorySource:
    """Copies files from a local directory into the landing zone.

    Skips files whose size and modification time both match the destination,
    which makes repeated runs cheap. Content hashing is left to the discovery
    stage, which has to read every file anyway.
    """

    name = "local_directory"

    def __init__(
        self,
        root: str | Path,
        *,
        extensions: Iterable[str] | None = None,
        subdirectory: str = "",
    ) -> None:
        """
        Args:
            root: Directory to copy from.
            extensions: Extensions to include; None copies everything.
            subdirectory: Optional prefix inside the landing zone, so several
                connectors can share one landing root without colliding.
        """
        self.root = Path(root)
        self.extensions = {e.lower() for e in extensions} if extensions else None
        self.subdirectory = subdirectory.strip("/")

    def transfer(
        self,
        landing_root: str | Path,
        *,
        since_cursor: str | None = None,
        dry_run: bool = False,
    ) -> TransferReport:
        destination_root = Path(landing_root) / self.subdirectory if self.subdirectory else Path(landing_root)
        report = TransferReport(
            connector=self.name,
            landing_root=destination_root.as_posix(),
            started_at=datetime.now(timezone.utc).isoformat(),
        )

        if not self.root.exists():
            report.records.append(
                TransferRecord("", 0, "failed", f"source directory not found: {self.root}")
            )
            return report

        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            if self.extensions and path.suffix.lower() not in self.extensions:
                continue

            relative = path.relative_to(self.root).as_posix()
            target = destination_root / relative

            try:
                stat = path.stat()
                if _unchanged(path, target):
                    report.records.append(
                        TransferRecord(relative, stat.st_size, "skipped_unchanged")
                    )
                    continue

                if not dry_run:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)  # copy2 preserves mtime for the check above

                report.records.append(TransferRecord(relative, stat.st_size, "copied"))
            except OSError as exc:
                report.records.append(TransferRecord(relative, 0, "failed", str(exc)))

        LOGGER.info(
            "%s: %d copied, %d unchanged, %d failed",
            "Would transfer" if dry_run else "Transferred",
            report.copied, report.skipped, len(report.failed),
        )
        return report


class ManualUploadSource:
    """No-op connector for corpora placed in the landing zone out of band.

    The realistic case for a governed environment: an operator or a scheduled
    export drops files into the volume, and the pipeline's contract starts
    there. Modelling it as a connector rather than as a special case keeps the
    orchestrator uniform and keeps the transfer step visible in the run log
    instead of being an undocumented precondition.
    """

    name = "manual_upload"

    def transfer(
        self,
        landing_root: str | Path,
        *,
        since_cursor: str | None = None,
        dry_run: bool = False,
    ) -> TransferReport:
        root = Path(landing_root)
        report = TransferReport(
            connector=self.name,
            landing_root=root.as_posix(),
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        present = sum(1 for p in root.rglob("*") if p.is_file()) if root.exists() else 0
        LOGGER.info("Manual upload: %d file(s) already present in %s", present, root)
        return report


def _unchanged(source: Path, target: Path) -> bool:
    """True when size and mtime both match, so the copy can be skipped."""
    if not target.exists():
        return False
    source_stat = source.stat()
    target_stat = target.stat()
    return (
        source_stat.st_size == target_stat.st_size
        and int(source_stat.st_mtime) == int(target_stat.st_mtime)
    )


def transfer_all(
    connectors: Sequence[SourceConnector],
    landing_root: str | Path,
    *,
    dry_run: bool = False,
) -> list[TransferReport]:
    """Run several connectors into one landing zone."""
    return [c.transfer(landing_root, dry_run=dry_run) for c in connectors]
