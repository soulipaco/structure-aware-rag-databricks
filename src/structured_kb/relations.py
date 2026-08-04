"""Cross-document reference detection.

Enterprise documents point at each other constantly — "as described in the
escalation procedure", "see Appendix B of the service specification". Flat chunk
retrieval loses every one of those edges, so an answer that depends on two
documents can only ever be half right.

This module does the first half of recovering them: **detection**. It scans
extracted text for reference-shaped phrases and returns them as candidates.

Detection and resolution are deliberately separate passes:

* Detection is per-document, cheap, deterministic, and tuned for recall.
* Resolution needs the whole corpus to map a candidate string onto a real
  document id, and it is where precision is won or lost.

Until resolution runs, candidates stay in ``unresolved`` and ``resolved`` is an
honest empty list. :func:`resolve` implements a conservative exact/normalised
match; anything it cannot confidently match stays unresolved rather than being
attached to a plausible-looking document.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from .contracts import (
    ExtractionResult,
    KnowledgeChunk,
    ReferenceSet,
    RelationEdge,
    stable_id,
)

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class CfrCitation:
    """One exact CFR section citation observed in source text."""

    mention: str
    title_number: int
    section: str

    @property
    def canonical(self) -> str:
        return f"{self.title_number} CFR {self.section}"


_CFR_GROUP = re.compile(
    r"§{1,2}\s*"
    r"((?:\d{1,3}\.)?\d+(?:\([a-zA-Z0-9ivxIVX]+\))*"
    r"(?:\s*(?:,|and|or)\s*(?:\d{1,3}\.)?\d+"
    r"(?:\([a-zA-Z0-9ivxIVX]+\))*)*)"
)
_CFR_SECTION = re.compile(r"\b(\d{1,3}\.\d+)(?:\([a-zA-Z0-9ivxIVX]+\))*")


def detect_cfr_citations(text: str, *, title_number: int = 21) -> list[CfrCitation]:
    """Parse explicit section-symbol citations without inferring missing targets."""
    found: list[CfrCitation] = []
    seen: set[str] = set()
    for group in _CFR_GROUP.finditer(text):
        for match in _CFR_SECTION.finditer(group.group(1)):
            section = match.group(1)
            canonical = f"{title_number} CFR {section}"
            if canonical in seen:
                continue
            seen.add(canonical)
            found.append(
                CfrCitation(
                    mention=match.group(0),
                    title_number=title_number,
                    section=section,
                )
            )
    return found


def build_cfr_edges(
    extractions: Sequence[ExtractionResult],
    *,
    project_id: str,
    collection_id: str,
) -> list[RelationEdge]:
    """Resolve observed CFR citations against exact structural nodes in the corpus."""
    targets: dict[str, list[tuple[str, str]]] = {}
    for result in extractions:
        for section in result.sections:
            citation = _section_citation(section.source_location)
            if citation:
                targets.setdefault(citation, []).append(
                    (result.source_id, section.section_id)
                )

    edges: list[RelationEdge] = []
    for result in extractions:
        corpus_version = str(result.metadata.get("corpus_version", ""))
        title_number = int(result.metadata.get("title_number", 21))
        for section in result.sections:
            source_citation = _section_citation(section.source_location)
            if not source_citation:
                continue
            for observed_citation in detect_cfr_citations(
                section.content, title_number=title_number
            ):
                if observed_citation.canonical == source_citation:
                    continue
                matches = targets.get(observed_citation.canonical, [])
                status = (
                    "resolved" if len(matches) == 1
                    else "ambiguous" if len(matches) > 1
                    else "out_of_corpus"
                )
                target_document_id, target_node_id = (
                    matches[0] if len(matches) == 1 else ("", "")
                )
                edges.append(
                    RelationEdge(
                        edge_id=stable_id(
                            project_id,
                            collection_id,
                            section.section_id,
                            observed_citation.canonical,
                            observed_citation.mention,
                        ),
                        project_id=project_id,
                        collection_id=collection_id,
                        source_document_id=result.source_id,
                        source_node_id=section.section_id,
                        source_citation=source_citation,
                        target_document_id=target_document_id,
                        target_node_id=target_node_id,
                        target_citation=observed_citation.canonical,
                        observed_mention=observed_citation.mention,
                        relation_type="cfr_section_reference",
                        resolution_status=status,
                        corpus_version=corpus_version,
                    )
                )
    return edges


def build_cfr_chunk_edges(
    chunks: Sequence[KnowledgeChunk],
    *,
    project_id: str,
    collection_id: str,
) -> list[RelationEdge]:
    """Build persistable one-hop edges between separately citable chunks."""
    targets: dict[str, list[KnowledgeChunk]] = {}
    for chunk in chunks:
        citations = detect_cfr_citations(chunk.heading_path)
        if citations:
            targets.setdefault(citations[-1].canonical, []).append(chunk)

    edges: list[RelationEdge] = []
    for chunk in chunks:
        source_citations = detect_cfr_citations(chunk.heading_path)
        if not source_citations:
            continue
        source_citation = source_citations[-1].canonical
        corpus_version = _version_from_source_ref(chunk.source_ref)
        for citation in detect_cfr_citations(chunk.evidence_text):
            if citation.canonical == source_citation:
                continue
            matches = targets.get(citation.canonical, [])
            target_documents = {target.document_id for target in matches}
            if len(target_documents) > 1:
                matches = []
                status = "ambiguous"
            elif matches:
                status = "resolved"
            else:
                status = "out_of_corpus"

            edge_targets: list[KnowledgeChunk | None] = list(matches) or [None]
            for target in edge_targets:
                target_node_id = target.chunk_id if target else ""
                edges.append(
                    RelationEdge(
                        edge_id=stable_id(
                            project_id,
                            collection_id,
                            chunk.chunk_id,
                            citation.canonical,
                            target_node_id,
                        ),
                        project_id=project_id,
                        collection_id=collection_id,
                        source_document_id=chunk.document_id,
                        source_node_id=chunk.chunk_id,
                        source_citation=source_citation,
                        target_document_id=target.document_id if target else "",
                        target_node_id=target_node_id,
                        target_citation=citation.canonical,
                        observed_mention=citation.mention,
                        relation_type="cfr_section_reference",
                        resolution_status=status,
                        corpus_version=corpus_version,
                    )
                )
    return edges


def _section_citation(source_location: str) -> str:
    prefix = "ecfr:"
    return source_location[len(prefix):].strip() if source_location.startswith(prefix) else ""


def _version_from_source_ref(source_ref: Mapping[str, object]) -> str:
    document = str(source_ref.get("document", ""))
    match = re.search(r"(\d{4}-\d{2}-\d{2})", document)
    return match.group(1) if match else ""

#: Phrases that introduce a reference, followed by a title-cased phrase.
#:
#: The title-case run is what makes this precise: document titles are
#: capitalised and the surrounding prose is not, so the phrase ends naturally at
#: the first lowercase word. "See the Approval Thresholds document for..." yields
#: exactly "Approval Thresholds".
#:
#: The quantifier is greedy on purpose. A non-greedy one stops at the first word
#: boundary and captures "Approval", which then resolves to nothing.
#: Case-insensitivity is scoped to the cue with ``(?i:...)``. Applying it to the
#: whole pattern would defeat the title-case run, which depends on ``[A-Z]``
#: meaning an actual capital.
_CUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?i:see also|see|refer to|described in|defined in|as per|per the|"
        r"documented in|specified in)\s+"
        r"(?:(?i:the)\s+)?[\"'“]?"
        r"([A-Z][A-Za-z0-9\-]*(?:\s+[A-Z][A-Za-z0-9\-]*){0,7})",
    ),
    re.compile(
        r"\b(?:section|appendix|annex|chapter|clause)\s+([A-Z0-9][A-Za-z0-9.\-]{0,12})\b",
        re.IGNORECASE,
    ),
)

#: Explicit file mentions.
_FILE_PATTERN = re.compile(
    r"\b([\w][\w \-]{2,60}\.(?:md|txt|csv|tsv|json|xlsx|docx|pdf|pptx))\b",
    re.IGNORECASE,
)

#: Words that make a match a false positive even when the shape is right.
_STOP_TARGETS = frozenset({
    "the following", "below", "above", "this document", "the document",
    "the table", "the list", "the same", "it", "them", "this section",
})


def detect(result: ExtractionResult) -> ReferenceSet:
    """Scan an extraction result for candidate references to other documents."""
    text = result.text
    candidates: list[str] = []

    for pattern in _CUE_PATTERNS:
        for match in pattern.finditer(text):
            candidates.append(match.group(1).strip(" .,:;\"'"))

    for match in _FILE_PATTERN.finditer(text):
        candidates.append(match.group(1).strip())

    unresolved = _dedupe(candidates)

    LOGGER.debug(
        "References in %s: %d candidate(s)", result.file_name, len(unresolved)
    )
    return ReferenceSet(
        source_id=result.source_id,
        file_name=result.file_name,
        resolved=[],
        unresolved=unresolved,
    )


def _dedupe(values: Iterable[str]) -> list[str]:
    """Case-insensitive dedupe that drops noise, preserving first-seen order."""
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        cleaned = re.sub(r"\s+", " ", value).strip()
        key = cleaned.lower()
        if len(key) < 4 or key in _STOP_TARGETS or key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
    return out


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def resolve(
    reference_sets: Sequence[ReferenceSet],
    corpus: Mapping[str, str],
) -> list[ReferenceSet]:
    """Attach candidates to real documents where the match is unambiguous.

    Args:
        reference_sets: Output of :func:`detect`, one per document.
        corpus: ``source_id -> title or file name`` for every known document.

    Returns:
        New :class:`ReferenceSet` objects with confident matches moved into
        ``resolved``. A candidate matching zero or several documents stays
        unresolved: a wrong edge is worse than a missing one, because it sends
        context assembly to an unrelated document with full confidence.
    """
    lookup: dict[str, list[str]] = {}
    for source_id, title in corpus.items():
        for key in _keys_for(title):
            lookup.setdefault(key, []).append(source_id)

    out: list[ReferenceSet] = []
    for reference_set in reference_sets:
        resolved: list[dict[str, str]] = []
        still_unresolved: list[str] = []

        for candidate in reference_set.unresolved:
            matches = {
                sid
                for key in _keys_for(candidate)
                for sid in lookup.get(key, [])
                if sid != reference_set.source_id  # ignore self-references
            }
            if len(matches) == 1:
                resolved.append({
                    "target_source_id": matches.pop(),
                    "mention": candidate,
                    "method": "normalised_title_match",
                })
            else:
                still_unresolved.append(candidate)

        out.append(ReferenceSet(
            source_id=reference_set.source_id,
            file_name=reference_set.file_name,
            resolved=resolved,
            unresolved=still_unresolved,
        ))

    total_resolved = sum(len(r.resolved) for r in out)
    LOGGER.info(
        "Reference resolution: %d resolved, %d still unresolved across %d document(s)",
        total_resolved, sum(len(r.unresolved) for r in out), len(out),
    )
    return out


def _keys_for(value: str) -> set[str]:
    """Normalised match keys for a title or mention.

    Generating both the full normalised form and a stem-without-extension lets
    "escalation procedure" match ``escalation_procedure.md`` without resorting
    to fuzzy matching, which is where false edges come from.
    """
    lowered = value.strip().lower()
    stem = re.sub(r"\.(md|txt|csv|tsv|json|xlsx|docx|pdf|pptx)$", "", lowered)
    keys = set()
    for form in (lowered, stem):
        squashed = re.sub(r"[^a-z0-9]+", " ", form).strip()
        if len(squashed) >= 4:
            keys.add(squashed)
    return keys


def graph(reference_sets: Sequence[ReferenceSet]) -> dict[str, list[str]]:
    """Adjacency list of resolved document-to-document edges."""
    edges: dict[str, list[str]] = {}
    for reference_set in reference_sets:
        targets = sorted({r["target_source_id"] for r in reference_set.resolved})
        if targets:
            edges[reference_set.source_id] = targets
    return edges
