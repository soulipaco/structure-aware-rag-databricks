"""Stage 6 — enrichment, with a verified groundedness gate.

This is where model-generated text enters the system, so it is where the
project's central rule is enforced:

    Generated text may help a chunk be *found*. It may never become the
    *evidence* an answer is justified with.

The mechanism is the two text fields on :class:`KnowledgeChunk`:

``retrieval_text``
    What gets embedded. May be generated, and carries the heading breadcrumb.
    Its only job is matching a query.
``evidence_text``
    Source-observed prose. This is what may be quoted.

When a model rewrites a passage substantially, ``retrieval_text`` becomes the
rewrite while ``evidence_text`` stays the original. The chunk becomes easier to
find without the rewrite ever being mistaken for what the document said.

**The gate is verified, not trusted.** A model's self-reported
``groundedness`` is treated as a claim. :func:`verify_grounding` independently
checks generated content against its source passages — exact values must survive
(a changed number is a fabricated number) and vocabulary must overlap. The
weaker of the claimed and measured verdicts wins, and only grounded/partial
content is marked indexable.

Three things are deliberately *not* here: no chunk is dropped for failing the
gate (it is written with ``indexable=False`` so the audit trail survives), no
model failure aborts a run (enrichment falls back to observed passthrough), and
no empty supporting field is filled with a plausible guess.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence

from ..config import CHARS_PER_TOKEN, Settings
from ..contracts import (
    Derivation,
    Groundedness,
    KnowledgeChunk,
    RawChunk,
    sha256_text,
    stable_id,
)
from . import prompts
from .llm import LLMClient, LLMResponse, PassthroughClient

LOGGER = logging.getLogger(__name__)

#: Chunks per model call. Batching gives the model neighbouring context to merge
#: across, while staying small enough that one malformed response costs little.
BATCH_SIZE = 8

#: Minimum share of a generated section's meaningful words that must also appear
#: in its source passages. Below this, the text is treated as unsupported
#: regardless of what the model claimed.
MIN_TOKEN_OVERLAP = 0.35

#: Overlap above this, with all exact values preserved, counts as grounded.
STRONG_TOKEN_OVERLAP = 0.60

#: Numbers, currency, percentages, durations, and identifier-shaped tokens.
#: These are the parts of a document a reader acts on, so a generated section
#: that alters or invents one is unsupported no matter how well it reads.
_VALUE_PATTERN = re.compile(
    r"(?:"
    r"\d+(?:[.,]\d+)*\s*%"              # 12.5%
    r"|[£$€]\s?\d+(?:[.,]\d+)*"         # $1,200
    r"|\b\d+(?:[.,]\d+)*\s*"
    r"(?:days?|hours?|minutes?|weeks?|months?|years?|business days?)\b"
    r"|\b[A-Z]{2,6}[-_]\d{2,}\b"        # QA-001
    r"|\b\d+(?:[.,]\d+)+\b"             # 3.14, 1,000
    r"|\b\d{2,}\b"                      # 90
    r")",
    re.IGNORECASE,
)

_WORD = re.compile(r"[a-z0-9]{4,}")

_STOPWORDS = frozenset({
    "this", "that", "these", "those", "with", "from", "have", "been", "will",
    "must", "should", "shall", "when", "where", "which", "their", "there",
    "then", "than", "also", "such", "each", "into", "only", "other", "more",
    "some", "any", "all", "may", "can", "the", "and", "for", "are", "was",
    "were", "not", "but", "you", "your", "section", "document", "following",
})


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def enrich(
    chunks: Sequence[RawChunk],
    *,
    client: LLMClient | None = None,
    settings: Settings | None = None,
    document_title: str = "",
    guidance: str = "",
    batch_size: int = BATCH_SIZE,
) -> list[KnowledgeChunk]:
    """Enrich raw chunks into indexable knowledge chunks.

    Non-indexable chunks (provenance/meta content) bypass the model entirely —
    there is no reason to spend a call on text that will never be embedded.
    """
    client = client or PassthroughClient()
    out: list[KnowledgeChunk] = []

    meta = [c for c in chunks if not c.indexable]
    indexable = [c for c in chunks if c.indexable]

    for meta_chunk in meta:
        out.append(
            _passthrough_chunk(
                meta_chunk,
                groundedness=Groundedness.NOT_APPLICABLE,
                indexable=False,
            )
        )

    for start in range(0, len(indexable), max(1, batch_size)):
        batch = indexable[start:start + max(1, batch_size)]
        out.extend(
            _enrich_batch(
                batch,
                client=client,
                document_title=document_title,
                guidance=guidance,
            )
        )

    for order, knowledge_chunk in enumerate(out):
        knowledge_chunk.chunk_order = order

    LOGGER.info(
        "Enriched %d raw chunk(s) into %d knowledge chunk(s) (%d indexable) via %s",
        len(chunks), len(out), sum(1 for c in out if c.indexable), client.name,
    )
    return out


def _enrich_batch(
    batch: Sequence[RawChunk],
    *,
    client: LLMClient,
    document_title: str,
    guidance: str,
) -> list[KnowledgeChunk]:
    """Enrich one batch, degrading to passthrough on any failure."""
    if not client.available:
        LOGGER.debug("Client %s unavailable — passthrough for %d chunk(s)", client.name, len(batch))
        return [_passthrough_chunk(c) for c in batch]

    blocks = [
        {"chunk_id": c.raw_chunk_id, "heading": c.heading_path, "text": c.text}
        for c in batch
    ]
    user_prompt = prompts.build_user_prompt(
        document_title=document_title or batch[0].relative_path,
        heading_path=batch[0].heading_path,
        category=batch[0].scope.get("category", ""),
        source_blocks=prompts.render_source_blocks(blocks),
        guidance=guidance,
    )

    response: LLMResponse = client.complete(
        prompts.SYSTEM, user_prompt, prompt_version=prompts.PROMPT_VERSION
    )
    payload = response.json()

    if not response.ok or payload is None:
        LOGGER.warning(
            "Enrichment fell back to passthrough for %d chunk(s): %s",
            len(batch), response.error or "unparseable response",
        )
        return [_passthrough_chunk(c) for c in batch]

    sections = payload.get("sections")
    if not isinstance(sections, list) or not sections:
        LOGGER.warning("Response contained no sections — passthrough for %d chunk(s)", len(batch))
        return [_passthrough_chunk(c) for c in batch]

    by_id = {c.raw_chunk_id: c for c in batch}
    out: list[KnowledgeChunk] = []

    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            continue
        built = _build_chunk(
            section,
            batch=batch,
            by_id=by_id,
            response=response,
            index=index,
        )
        if built is not None:
            out.append(built)

    if not out:
        return [_passthrough_chunk(c) for c in batch]

    # Any source chunk the model silently dropped is preserved as observed
    # passthrough. Losing content because a model omitted it would be a
    # data-loss bug that no test could see.
    covered = {sid for chunk in out for sid in chunk.source_chunk_ids}
    for chunk in batch:
        if chunk.raw_chunk_id not in covered:
            LOGGER.debug("Chunk %s not covered by any section — kept as observed", chunk.raw_chunk_id)
            out.append(_passthrough_chunk(chunk))

    return out


def _build_chunk(
    section: dict,
    *,
    batch: Sequence[RawChunk],
    by_id: dict[str, RawChunk],
    response: LLMResponse,
    index: int,
) -> KnowledgeChunk | None:
    """Build one knowledge chunk from a returned section, applying the gate."""
    content = str(section.get("content") or "").strip()
    if not content:
        return None

    source_ids = [
        str(sid) for sid in (section.get("source_chunk_ids") or []) if str(sid) in by_id
    ]
    anchors = [by_id[sid] for sid in source_ids] or list(batch)
    anchor = anchors[0]
    source_text = "\n\n".join(a.text for a in anchors)

    claimed_derivation = _as_derivation(section.get("derivation"))
    claimed_grounding = _as_groundedness(section.get("groundedness"))

    # Verify rather than trust. The weaker verdict wins.
    measured_grounding, notes = verify_grounding(content, source_text)
    groundedness = _weaker(claimed_grounding, measured_grounding)

    # Content identical to its source is observed regardless of what the model
    # claimed; content that changed is generated regardless of what it claimed.
    derivation = (
        Derivation.OBSERVED
        if _is_verbatim(content, source_text)
        else (claimed_derivation if claimed_derivation is Derivation.LLM_GENERATED
              else Derivation.LLM_GENERATED)
    )

    # Evidence is always the source's own words. When the model rewrote the
    # passage, the rewrite becomes retrieval text only.
    evidence_text = content if derivation is Derivation.OBSERVED else source_text
    breadcrumb = anchor.heading_path or ""
    retrieval_text = f"{breadcrumb}: {content}" if breadcrumb else content

    keywords = _string_list(section.get("keywords"))
    questions = _string_list(section.get("example_questions"))
    scenarios = _string_list(section.get("applicable_scenarios"))
    summary = str(section.get("summary") or "").strip()

    confidence = _clamp(section.get("confidence"), default=0.85)
    if notes:
        # A section that failed a verification check does not get to keep a
        # high self-reported confidence.
        confidence = min(confidence, 0.5)

    return KnowledgeChunk(
        chunk_id=stable_id(anchor.document_id, "enriched", str(index), sha256_text(content)),
        document_id=anchor.document_id,
        source_chunk_ids=source_ids or [anchor.raw_chunk_id],
        title=str(section.get("title") or anchor.heading_path or "Untitled section").strip(),
        evidence_text=evidence_text,
        retrieval_text=retrieval_text,
        heading_path=breadcrumb,
        derivation=derivation,
        groundedness=groundedness,
        evidence_present=bool(keywords or questions or scenarios),
        source_ref={
            "document": anchor.relative_path,
            "heading_path": breadcrumb,
            "source_chunk_ids": source_ids or [anchor.raw_chunk_id],
            "verification_notes": notes,
        },
        confidence=confidence,
        model_name=response.model,
        model_prompt_version=response.prompt_version,
        keywords=keywords,
        example_questions=questions,
        applicable_scenarios=scenarios,
        summary=summary,
        scope=dict(anchor.scope),
        token_estimate=max(1, len(retrieval_text) // CHARS_PER_TOKEN),
        indexable=groundedness.is_indexable,
        content_hash=sha256_text(content),
    )


def _passthrough_chunk(
    chunk: RawChunk,
    *,
    groundedness: Groundedness = Groundedness.GROUNDED,
    indexable: bool | None = None,
) -> KnowledgeChunk:
    """Wrap a raw chunk as an observed knowledge chunk, unchanged.

    Used for meta content, for unavailable or failed model calls, and for source
    chunks a model omitted. Because nothing was generated, the record is
    correctly attributed as observed with full confidence.
    """
    breadcrumb = chunk.heading_path or ""
    retrieval_text = f"{breadcrumb}: {chunk.text}" if breadcrumb else chunk.text

    return KnowledgeChunk(
        chunk_id=stable_id(chunk.document_id, "observed", str(chunk.chunk_index), chunk.text_hash),
        document_id=chunk.document_id,
        source_chunk_ids=[chunk.raw_chunk_id],
        title=breadcrumb or chunk.relative_path,
        evidence_text=chunk.text,
        retrieval_text=retrieval_text,
        heading_path=breadcrumb,
        derivation=Derivation.OBSERVED,
        groundedness=groundedness,
        evidence_present=False,
        source_ref={
            "document": chunk.relative_path,
            "heading_path": breadcrumb,
            "source_chunk_ids": [chunk.raw_chunk_id],
            "verification_notes": [],
        },
        confidence=1.0,
        model_name="",
        model_prompt_version="",
        scope=dict(chunk.scope),
        token_estimate=chunk.token_estimate,
        indexable=chunk.indexable if indexable is None else indexable,
        content_hash=chunk.text_hash,
    )


# ---------------------------------------------------------------------------
# Grounding verification
# ---------------------------------------------------------------------------


def verify_grounding(generated: str, source: str) -> tuple[Groundedness, list[str]]:
    """Check generated text against its source passages.

    Returns the measured verdict and a list of specific failures.

    Two independent checks:

    1. **Value preservation.** Every number, amount, percentage, duration, and
       identifier in the generated text must appear in the source. This catches
       the failure mode that matters most: fluent text with an altered
       threshold reads as authoritative and is wrong in the one place a reader
       will act on.
    2. **Vocabulary overlap.** Enough of the generated text's meaningful words
       must come from the source. This catches wholesale invention, which
       produces text with no lexical relationship to its input.
    """
    notes: list[str] = []
    generated_clean = generated.strip()

    if not generated_clean:
        return Groundedness.UNSUPPORTED, ["generated content is empty"]
    if not source.strip():
        return Groundedness.UNSUPPORTED, ["no source passages to verify against"]

    source_values = _values(source)
    invented = [v for v in _values(generated_clean) if v not in source_values]
    if invented:
        notes.append(
            "values not present in source: " + ", ".join(sorted(invented)[:5])
        )

    source_words = _words(source)
    generated_words = _words(generated_clean)
    if not generated_words:
        overlap = 1.0  # nothing meaningful to check, e.g. a heading fragment
    else:
        overlap = len(generated_words & source_words) / len(generated_words)

    if overlap < MIN_TOKEN_OVERLAP:
        notes.append(f"low vocabulary overlap with source ({overlap:.0%})")

    if invented or overlap < MIN_TOKEN_OVERLAP:
        return Groundedness.UNSUPPORTED, notes
    if overlap >= STRONG_TOKEN_OVERLAP:
        return Groundedness.GROUNDED, notes
    return Groundedness.PARTIAL, notes


def _values(text: str) -> set[str]:
    """Normalised exact values, so ``1,000`` and ``1000`` compare equal."""
    return {
        re.sub(r"[\s,]", "", m.group(0)).lower()
        for m in _VALUE_PATTERN.finditer(text)
    }


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS}


def _is_verbatim(generated: str, source: str) -> bool:
    """True when the generated text is the source text, modulo whitespace."""
    def normalise(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip().lower()

    return normalise(generated) in normalise(source)


def _weaker(a: Groundedness, b: Groundedness) -> Groundedness:
    order = {
        Groundedness.NOT_APPLICABLE: 0,
        Groundedness.UNSUPPORTED: 1,
        Groundedness.PARTIAL: 2,
        Groundedness.GROUNDED: 3,
    }
    return a if order[a] <= order[b] else b


# ---------------------------------------------------------------------------
# Coercion helpers — model output is untrusted input
# ---------------------------------------------------------------------------


def _as_derivation(value: object) -> Derivation:
    try:
        return Derivation(str(value).strip().lower())
    except ValueError:
        return Derivation.LLM_GENERATED


def _as_groundedness(value: object) -> Groundedness:
    try:
        return Groundedness(str(value).strip().lower())
    except ValueError:
        # An unrecognised value is not an endorsement.
        return Groundedness.PARTIAL


def _string_list(value: object) -> list[str]:
    """Coerce to a clean list of strings, dropping blanks and duplicates."""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = str(item).strip()
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return out


def _clamp(value: object, *, default: float) -> float:
    if not isinstance(value, (str, int, float)):
        return default
    try:
        return max(0.0, min(1.0, float(value)))
    except ValueError:
        return default
