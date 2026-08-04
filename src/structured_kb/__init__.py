"""structured_kb — structure-preserving document intelligence for Databricks.

A document pipeline that keeps the two things flat chunk-and-embed throws away:
the **structure** a document was written with, and the **provenance** of every
value derived from it.

The stages, in order:

.. code-block:: text

    upstream source
        -> governed landing zone            (structured_kb.sources)
        -> discovery + manifest             (structured_kb.discovery)
        -> per-file extraction plan         (structured_kb.planning)
        -> file-aware extraction            (structured_kb.extraction)
        -> quality validation               (structured_kb.quality)
        -> cross-document references        (structured_kb.relations)
        -> knowledge-base authoring         (structured_kb.authoring)
        -> heading-aware chunking           (structured_kb.chunking)
        -> gated model enrichment           (structured_kb.enrichment)
        -> table + vector index             (structured_kb.indexing)
        -> retrieval + context assembly     (structured_kb.retrieval)

Two rules run through all of it:

**Generated text is a retrieval aid, never evidence.** Model output may make a
chunk findable; only source-observed text may be quoted. Enforced by the two
text fields on :class:`~structured_kb.contracts.KnowledgeChunk` and verified by
:func:`~structured_kb.enrichment.verify_grounding`.

**Semantic search and hierarchical expansion are complementary.** Search finds
candidates; walking the section tree restores the context a leaf chunk is
missing. See :mod:`structured_kb.retrieval`.

Nothing in the import path requires Spark, a Databricks workspace, or a model
endpoint. Those live behind protocols with local implementations, so the whole
pipeline runs and is tested offline::

    from structured_kb import Settings, pipeline
    from structured_kb.demo import SyntheticCorpus

    settings = Settings(landing_root="./data/landing")
    SyntheticCorpus().materialise(settings.landing_root)
    report = pipeline.run(settings)
    print(report.summary())
"""

from __future__ import annotations

__version__ = "0.1.0"

from .config import Settings
from .contracts import (
    Derivation,
    DiscoveredFile,
    DocumentProvenance,
    ExtractionResult,
    Groundedness,
    KbDocument,
    KnowledgeChunk,
    PlanEntry,
    QualityReport,
    RawChunk,
    ReferenceSet,
    RetrievalResult,
    RetrievedChunk,
    Section,
    Table,
)
from .retrieval import RetrievalScope, Retriever, assemble_context

__all__ = [
    "Derivation",
    "DiscoveredFile",
    "DocumentProvenance",
    "ExtractionResult",
    "Groundedness",
    "KbDocument",
    "KnowledgeChunk",
    "PlanEntry",
    "QualityReport",
    "RawChunk",
    "ReferenceSet",
    "RetrievalResult",
    "RetrievalScope",
    "RetrievedChunk",
    "Retriever",
    "Section",
    "Settings",
    "Table",
    "__version__",
    "assemble_context",
]
