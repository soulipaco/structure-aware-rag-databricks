"""Stage 1 — discovery.

Walks the governed landing zone, classifies every file, and writes a manifest.
Writes nothing else: discovery is read-only and safe to run at any time, which
makes it the cheapest way to answer "what would the pipeline do?".

Why a landing zone at all, rather than reading from the upstream system on
demand? Three reasons, and they are the same three in any regulated setting:

* **Stable identity.** A file's ``source_id`` is derived from its path inside
  the landing zone, so it survives re-uploads and content edits. Ids derived
  from an upstream system's internal identifiers break when that system is
  reorganised.
* **Auditable point-in-time state.** The manifest records the content hash and
  modification time actually processed. Without it, "why does the index say
  that?" is unanswerable.
* **Access boundary.** The pipeline needs read access to one governed location
  rather than credentials for every upstream source.

Transferring content into the landing zone is deliberately out of scope: see
:mod:`structured_kb.sources` for the connector interface.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from .contracts import DiscoveredFile

LOGGER = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md", ".txt", ".csv", ".tsv", ".json", ".xml",
        ".xlsx", ".docx", ".pdf", ".pptx",
    }
)

#: Office lock files and macOS resource forks. Present in every real corpus and
#: never content.
_SKIP_PREFIXES = ("~$", "._", ".~")

_EXTENSION_TO_TYPE: dict[str, str] = {
    ".md": "markdown",
    ".txt": "text",
    ".csv": "delimited",
    ".tsv": "delimited",
    ".json": "json",
    ".xml": "xml",
    ".xlsx": "spreadsheet",
    ".docx": "word",
    ".pdf": "pdf",
    ".pptx": "slides",
}

#: Folder prefix -> category. Longest prefix wins, so order matters: the more
#: specific entries must come first.
#:
#: Classification is by location rather than by content sniffing because the
#: folder a document is filed under is a deliberate human statement about what
#: it is, and it stays stable while content is edited.
DEFAULT_CATEGORY_RULES: Sequence[tuple[str, str]] = (
    ("reference/glossary", "glossary"),
    ("reference", "reference"),
    ("policies/legal", "legal"),
    ("policies", "policy"),
    ("procedures/onboarding", "onboarding"),
    ("procedures", "procedure"),
    ("specifications", "specification"),
    ("accounts", "account_profile"),
    ("guides", "guide"),
)


def classify(relative_path: str, rules: Sequence[tuple[str, str]] = DEFAULT_CATEGORY_RULES) -> tuple[str, str]:
    """Return ``(category, source_group)`` for a landing-zone-relative path."""
    rel = relative_path.replace("\\", "/").lstrip("/")
    for prefix, category in rules:
        if rel == prefix or rel.startswith(prefix + "/"):
            return category, prefix.split("/")[0]
    return "uncategorised", rel.split("/")[0] if "/" in rel else "root"


def source_id_for(relative_path: str) -> str:
    """Stable id for a file, derived from its path and not its content.

    Deriving it from the path means an edited file keeps its identity, so the
    pipeline can tell "this document changed" from "this is a new document".
    """
    normalised = relative_path.replace("\\", "/").lstrip("/")
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:24]


def content_hash(path: Path) -> str:
    """Streaming SHA-256, so a large file does not have to fit in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65_536), b""):
            digest.update(block)
    return f"sha256:{digest.hexdigest()}"


def discover(
    landing_root: str | Path,
    *,
    extensions: Iterable[str] = SUPPORTED_EXTENSIONS,
    compute_hashes: bool = True,
    rules: Sequence[tuple[str, str]] = DEFAULT_CATEGORY_RULES,
) -> list[DiscoveredFile]:
    """Walk ``landing_root`` and return one manifest entry per usable file."""
    root = Path(landing_root)
    if not root.exists():
        raise FileNotFoundError(f"Landing zone does not exist: {root}")

    allowed = {e.lower() for e in extensions}
    entries: list[DiscoveredFile] = []
    skipped = 0

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.name.startswith(_SKIP_PREFIXES):
            skipped += 1
            continue

        extension = path.suffix.lower()
        if extension not in allowed:
            skipped += 1
            continue

        relative = path.relative_to(root).as_posix()
        category, source_group = classify(relative, rules)
        stat = path.stat()

        entry = DiscoveredFile(
            source_id=source_id_for(relative),
            relative_path=relative,
            absolute_path=path.as_posix(),
            file_name=path.name,
            extension=extension,
            file_type=_EXTENSION_TO_TYPE.get(extension, "unknown"),
            category=category,
            source_group=source_group,
            size_bytes=stat.st_size,
            modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

        if compute_hashes:
            try:
                entry.content_hash = content_hash(path)
            except OSError as exc:
                # An unreadable file is recorded as disabled with a reason
                # rather than dropped, so it shows up in the coverage report
                # instead of silently vanishing from the corpus.
                LOGGER.warning("Cannot hash %s: %s", relative, exc)
                entry.enabled = False
                entry.skip_reason = f"hash_error: {exc}"

        entries.append(entry)

    LOGGER.info(
        "Discovery complete: %d file(s) catalogued, %d skipped, root=%s",
        len(entries), skipped, root,
    )
    return entries


# ---------------------------------------------------------------------------
# Manifest persistence
# ---------------------------------------------------------------------------


def write_manifest(entries: Sequence[DiscoveredFile], path: str | Path) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = [vars(e) for e in entries]
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    LOGGER.info("Manifest written: %s (%d entries)", target, len(entries))


def load_manifest(path: str | Path) -> list[DiscoveredFile]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return [DiscoveredFile(**item) for item in raw]


def summarise(entries: Sequence[DiscoveredFile]) -> str:
    """Human-readable coverage breakdown, for the end of a pipeline run."""
    by_category: dict[str, int] = {}
    by_type: dict[str, int] = {}
    total_bytes = 0
    disabled = 0

    for entry in entries:
        if not entry.enabled:
            disabled += 1
            continue
        by_category[entry.category] = by_category.get(entry.category, 0) + 1
        by_type[entry.file_type] = by_type.get(entry.file_type, 0) + 1
        total_bytes += entry.size_bytes

    lines = [
        f"Enabled: {sum(by_category.values())} file(s), {total_bytes / 1_048_576:.2f} MB"
        + (f"  ({disabled} disabled)" if disabled else ""),
        "",
        "By category:",
    ]
    for name, count in sorted(by_category.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"  {name:<24} {count:>5}")
    lines.append("")
    lines.append("By file type:")
    for name, count in sorted(by_type.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"  {name:<24} {count:>5}")
    return "\n".join(lines)
