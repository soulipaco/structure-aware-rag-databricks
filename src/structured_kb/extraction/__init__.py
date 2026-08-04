"""Extraction stage — one extractor per file type, one shared output contract.

Importing this package registers every available extractor. Use
:func:`structured_kb.extraction.base.get` to resolve one by name and
:func:`available` / :func:`missing` to check coverage before a run.
"""

from __future__ import annotations

from .base import (
    NOT_IMPLEMENTED,
    BaseExtractor,
    Extractor,
    available,
    get,
    missing,
    register,
    to_markdown_table,
    versions,
)

# Importing each module runs its register() call.
from .delimited import DelimitedExtractor
from .ecfr_xml import EcfrXmlExtractor
from .jsonl import JsonExtractor
from .markdown import MarkdownExtractor

__all__ = [
    "NOT_IMPLEMENTED",
    "BaseExtractor",
    "DelimitedExtractor",
    "EcfrXmlExtractor",
    "Extractor",
    "JsonExtractor",
    "MarkdownExtractor",
    "available",
    "get",
    "missing",
    "register",
    "to_markdown_table",
    "versions",
]
