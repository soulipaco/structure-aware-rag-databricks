"""Enrichment stage — model-assisted normalisation behind a verified gate.

Generated text is allowed to make a chunk findable; it is never allowed to become
the evidence an answer cites. See :mod:`structured_kb.enrichment.normalizer`.
"""

from __future__ import annotations

from . import prompts
from .llm import (
    DatabricksServingClient,
    Exchange,
    LLMClient,
    LLMResponse,
    PassthroughClient,
    RecordingClient,
    safe_json,
)
from .normalizer import BATCH_SIZE, enrich, verify_grounding

__all__ = [
    "BATCH_SIZE",
    "DatabricksServingClient",
    "Exchange",
    "LLMClient",
    "LLMResponse",
    "PassthroughClient",
    "RecordingClient",
    "enrich",
    "prompts",
    "safe_json",
    "verify_grounding",
]
