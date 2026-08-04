"""Stage 5 — heading-aware chunking.

The problem this stage exists to solve: a chunk is retrieved alone, but it was
written to be read in context. Split a policy document on a fixed character
window and you get chunks like

    Approval is required in all cases except those listed above.

which is unsearchable (it shares no vocabulary with the question a user would
ask) and dangerous if retrieved (the exceptions are in a different chunk).

Two mechanisms, applied together:

**Heading-bounded splits.** Chunk boundaries follow the document's own headings
rather than a character count, so a chunk is a unit the author intended.

**Breadcrumb carried on every chunk.** Each chunk records the full path from the
document root — ``Approvals > Spending Limits > Exceptions`` — which is later
prepended to the embedded text. The same sentence becomes findable because the
embedding now carries the topic, and citable because the reader can see where it
sits.

Sections still larger than the target are split on paragraph boundaries with one
paragraph of overlap, so a rule spanning a boundary remains retrievable from
either side.

Provenance/meta sections are marked non-indexable rather than dropped: the
record stays for audit, but it never reaches the index. See
:mod:`structured_kb.authoring` for why those sections exist at all.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator, Sequence

from .config import (
    CHARS_PER_TOKEN,
    CHUNK_OVERLAP_PARAGRAPHS,
    META_SECTION_HEADINGS,
    TARGET_CHUNK_TOKENS,
)
from .contracts import KbDocument, RawChunk, sha256_text, stable_id

LOGGER = logging.getLogger(__name__)

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*$", re.MULTILINE)
_PARAGRAPH_SPLIT = re.compile(r"\n{2,}")


def is_meta_heading(title: str) -> bool:
    """True for provenance headings that must never be indexed."""
    return title.strip().lower().rstrip(":") in META_SECTION_HEADINGS


def chunk_document(
    document: KbDocument,
    *,
    target_tokens: int = TARGET_CHUNK_TOKENS,
    overlap_paragraphs: int = CHUNK_OVERLAP_PARAGRAPHS,
    project_id: str = "",
    collection_id: str = "",
) -> list[RawChunk]:
    """Split one authored document into heading-bounded chunks."""
    provenance = document.provenance
    document_id = provenance.document_id or stable_id(document.relative_path)
    target_chars = max(200, target_tokens * CHARS_PER_TOKEN)

    scope = {
        "project_id": project_id,
        "collection_id": collection_id,
        "category": provenance.category,
        "account_id": provenance.account_id,
        "form_id": provenance.form_id,
    }

    chunks: list[RawChunk] = []
    for block in _blocks(document.body, fallback_title=document.title):
        for piece in _split_to_size(block["content"], target_chars, overlap_paragraphs):
            text = piece.strip()
            if not text:
                continue

            index = len(chunks)
            chunks.append(
                RawChunk(
                    raw_chunk_id=stable_id(document_id, str(index), sha256_text(text)),
                    document_id=document_id,
                    relative_path=provenance.source_file or document.relative_path,
                    heading_path=block["heading_path"] or document.title,
                    heading_level=block["level"],
                    chunk_index=index,
                    text=text,
                    text_hash=sha256_text(text),
                    token_estimate=max(1, len(text) // CHARS_PER_TOKEN),
                    extraction_method="heading_chunker_v1",
                    indexable=block["indexable"],
                    scope=dict(scope),
                )
            )

    indexable = sum(1 for c in chunks if c.indexable)
    LOGGER.debug(
        "Chunked %s: %d chunk(s), %d indexable",
        document.relative_path, len(chunks), indexable,
    )
    return chunks


def chunk_documents(
    documents: Sequence[KbDocument],
    *,
    target_tokens: int = TARGET_CHUNK_TOKENS,
    overlap_paragraphs: int = CHUNK_OVERLAP_PARAGRAPHS,
    project_id: str = "",
    collection_id: str = "",
) -> list[RawChunk]:
    """Chunk many documents, preserving order."""
    out: list[RawChunk] = []
    for document in documents:
        out.extend(
            chunk_document(
                document,
                target_tokens=target_tokens,
                overlap_paragraphs=overlap_paragraphs,
                project_id=project_id,
                collection_id=collection_id,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Block splitting
# ---------------------------------------------------------------------------


def _blocks(body: str, *, fallback_title: str) -> Iterator[dict]:
    """Yield heading-bounded blocks with breadcrumbs and indexability.

    A block inherits non-indexability from its ancestors: subsections nested
    under a meta heading are metadata too, and indexing them would reintroduce
    exactly the noise the exclusion exists to prevent.
    """
    matches = list(_HEADING.finditer(body))

    if not matches:
        yield {
            "heading_path": fallback_title,
            "level": 1,
            "content": body,
            "indexable": True,
        }
        return

    # An H1 is the document title rather than a section of it, so it is not
    # pushed onto the breadcrumb stack.
    preamble = body[: matches[0].start()].strip()
    if preamble:
        yield {
            "heading_path": fallback_title,
            "level": 1,
            "content": preamble,
            # Text before any heading has no structural context. Excluding it
            # avoids indexing stray boilerplate as if it were content.
            "indexable": False,
        }

    stack: list[tuple[int, str, bool]] = []

    for position, match in enumerate(matches):
        level = len(match.group(1))
        title = match.group(2).strip()

        stack = [item for item in stack if item[0] < level]
        parent_is_meta = any(item[2] for item in stack)
        this_is_meta = is_meta_heading(title)
        stack.append((level, title, this_is_meta or parent_is_meta))

        end = matches[position + 1].start() if position + 1 < len(matches) else len(body)
        content = body[match.end():end]
        if not content.strip():
            continue

        path_parts = [t for lvl, t, _ in stack if lvl > 1] or [t for _, t, _ in stack]
        yield {
            "heading_path": " > ".join(path_parts),
            "level": level,
            "content": content,
            "indexable": not (this_is_meta or parent_is_meta),
        }


def _split_to_size(
    content: str, target_chars: int, overlap_paragraphs: int
) -> list[str]:
    """Split oversized content on paragraph boundaries, with overlap.

    Overlap is measured in paragraphs rather than characters so a boundary never
    lands mid-sentence, which would leave both halves unreadable.
    """
    text = content.strip()
    if len(text) <= target_chars:
        return [text]

    paragraphs = [p for p in _PARAGRAPH_SPLIT.split(text) if p.strip()]
    if len(paragraphs) <= 1:
        return _split_hard(text, target_chars)

    pieces: list[str] = []
    current: list[str] = []
    current_len = 0

    for paragraph in paragraphs:
        # A single paragraph over target gets its own piece rather than
        # dragging an unrelated neighbour over the limit with it.
        if len(paragraph) > target_chars:
            if current:
                pieces.append("\n\n".join(current))
                current, current_len = [], 0
            pieces.extend(_split_hard(paragraph, target_chars))
            continue

        if current_len + len(paragraph) > target_chars and current:
            pieces.append("\n\n".join(current))
            overlap = current[-overlap_paragraphs:] if overlap_paragraphs else []
            current = [*overlap, paragraph]
            current_len = sum(len(p) for p in current)
        else:
            current.append(paragraph)
            current_len += len(paragraph)

    if current:
        pieces.append("\n\n".join(current))

    return pieces


def _split_hard(text: str, target_chars: int) -> list[str]:
    """Last resort for a single unbroken block: split on sentence boundaries."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    pieces: list[str] = []
    current = ""

    for sentence in sentences:
        if len(current) + len(sentence) + 1 > target_chars and current:
            pieces.append(current.strip())
            current = sentence
        else:
            current = f"{current} {sentence}".strip()

    if current.strip():
        pieces.append(current.strip())

    # Only reachable for text with no sentence punctuation at all.
    return pieces or [text[i:i + target_chars] for i in range(0, len(text), target_chars)]


# ---------------------------------------------------------------------------
# Section tree — the basis for hierarchical context expansion
# ---------------------------------------------------------------------------


class SectionTree:
    """Navigable view of a document, rebuilt from chunk breadcrumbs.

    Built from the ``heading_path`` strings the chunker already recorded, so no
    second parse of the source is needed. This is what lets a retrieved leaf be
    widened to its parent or siblings at query time — see
    :mod:`structured_kb.retrieval`.
    """

    def __init__(self, chunks: Sequence[RawChunk]) -> None:
        self._by_path: dict[str, list[RawChunk]] = {}
        self._order: list[str] = []

        for chunk in chunks:
            if chunk.heading_path not in self._by_path:
                self._by_path[chunk.heading_path] = []
                self._order.append(chunk.heading_path)
            self._by_path[chunk.heading_path].append(chunk)

    @staticmethod
    def parent_path(heading_path: str) -> str | None:
        """The breadcrumb one level up, or None at the root."""
        if " > " not in heading_path:
            return None
        return heading_path.rsplit(" > ", 1)[0]

    def at(self, heading_path: str) -> list[RawChunk]:
        return list(self._by_path.get(heading_path, []))

    def parent_of(self, heading_path: str) -> list[RawChunk]:
        parent = self.parent_path(heading_path)
        return self.at(parent) if parent else []

    def siblings_of(self, heading_path: str) -> list[RawChunk]:
        """Chunks sharing this chunk's parent, excluding its own path."""
        parent = self.parent_path(heading_path)
        if parent is None:
            return []
        prefix = f"{parent} > "
        out: list[RawChunk] = []
        for path in self._order:
            if path != heading_path and path.startswith(prefix):
                out.extend(self._by_path[path])
        return out

    def descendants_of(self, heading_path: str) -> list[RawChunk]:
        prefix = f"{heading_path} > "
        out: list[RawChunk] = []
        for path in self._order:
            if path.startswith(prefix):
                out.extend(self._by_path[path])
        return out

    def paths(self) -> list[str]:
        return list(self._order)

    def outline(self) -> str:
        """Indented outline of the document, for inspection and debugging."""
        lines: list[str] = []
        for path in self._order:
            depth = path.count(" > ")
            leaf = path.rsplit(" > ", 1)[-1]
            count = len(self._by_path[path])
            lines.append(f"{'  ' * depth}- {leaf} ({count} chunk{'s' if count != 1 else ''})")
        return "\n".join(lines)
