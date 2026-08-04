"""Validate or acquire the date-pinned public eCFR demo corpus."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

ROOT = (
    Path(__file__).resolve().parents[1]
    if "__file__" in globals()
    else Path.cwd()
)
DEFAULT_MANIFEST = ROOT / "data" / "manifests" / "ecfr_title21_demo.json"
DEFAULT_OUTPUT = ROOT / "data" / "raw" / "ecfr"
USER_AGENT = "structured-kb-portfolio/0.1 (public-data reproducibility check)"


@dataclass(frozen=True)
class CorpusDocument:
    document_id: str
    title_number: int
    part_number: int
    url: str
    filename: str
    sha256: str


@dataclass(frozen=True)
class CorpusManifest:
    corpus_id: str
    corpus_version: str
    documents: tuple[CorpusDocument, ...]


def load_manifest(path: Path) -> CorpusManifest:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("manifest root must be an object")
    if value.get("schema_version") != 1:
        raise ValueError("unsupported manifest schema_version")

    corpus_id = _required_string(value, "corpus_id")
    corpus_version = _required_string(value, "corpus_version")
    raw_documents = value.get("documents")
    if not isinstance(raw_documents, list) or not raw_documents:
        raise ValueError("manifest documents must be a non-empty list")

    documents: list[CorpusDocument] = []
    filenames: set[str] = set()
    for raw in raw_documents:
        if not isinstance(raw, dict):
            raise ValueError("each manifest document must be an object")
        document = CorpusDocument(
            document_id=_required_string(raw, "document_id"),
            title_number=_required_int(raw, "title_number"),
            part_number=_required_int(raw, "part_number"),
            url=_required_string(raw, "url"),
            filename=_required_string(raw, "filename"),
            sha256=_required_string(raw, "sha256").lower(),
        )
        _validate_document(document, corpus_version)
        if document.filename in filenames:
            raise ValueError(f"duplicate filename: {document.filename}")
        filenames.add(document.filename)
        documents.append(document)
    return CorpusManifest(corpus_id, corpus_version, tuple(documents))


def fetch(document: CorpusDocument, *, timeout: float = 30.0) -> bytes:
    request = Request(document.url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get_content_type()
            if content_type not in {"application/xml", "text/xml"}:
                raise ValueError(
                    f"{document.document_id}: expected XML, received {content_type}"
                )
            raw = _read_limited(response, limit=5_000_000)
    except (HTTPError, URLError) as exc:
        raise RuntimeError(f"{document.document_id}: acquisition failed: {exc}") from exc

    _validate_bytes(raw, document)
    return raw


def verify_existing(document: CorpusDocument, output: Path) -> bytes:
    """Read and validate a previously staged corpus file without network access."""
    path = output / document.filename
    raw = path.read_bytes()
    _validate_bytes(raw, document)
    return raw


def _validate_bytes(raw: bytes, document: CorpusDocument) -> None:
    actual_sha256 = hashlib.sha256(raw).hexdigest()
    if actual_sha256 != document.sha256:
        raise ValueError(
            f"{document.document_id}: SHA-256 mismatch; expected {document.sha256}, "
            f"received {actual_sha256}"
        )
    _validate_xml(raw, document)


def _read_limited(stream: BinaryIO, *, limit: int) -> bytes:
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"response exceeds the {limit}-byte safety limit")
    return raw


def _validate_xml(raw: bytes, document: CorpusDocument) -> None:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"{document.document_id}: malformed XML: {exc}") from exc
    if root.tag != "DIV5" or root.attrib.get("TYPE") != "PART":
        raise ValueError(f"{document.document_id}: response is not one eCFR part")
    if root.attrib.get("N") != str(document.part_number):
        raise ValueError(
            f"{document.document_id}: expected part {document.part_number}, "
            f"received {root.attrib.get('N')!r}"
        )
    if not any(node.attrib.get("TYPE") == "SECTION" for node in root.iter("DIV8")):
        raise ValueError(f"{document.document_id}: response contains no sections")


def _validate_document(document: CorpusDocument, corpus_version: str) -> None:
    expected_fragment = (
        f"/full/{corpus_version}/title-{document.title_number}.xml?"
        f"part={document.part_number}"
    )
    if not document.url.startswith("https://www.ecfr.gov/api/versioner/v1/"):
        raise ValueError(f"{document.document_id}: URL is not the official eCFR API")
    if expected_fragment not in document.url:
        raise ValueError(
            f"{document.document_id}: URL does not match manifest date/title/part"
        )
    if Path(document.filename).name != document.filename or not document.filename.endswith(".xml"):
        raise ValueError(f"{document.document_id}: filename must be a plain .xml name")
    if len(document.sha256) != 64 or any(c not in "0123456789abcdef" for c in document.sha256):
        raise ValueError(f"{document.document_id}: sha256 must contain 64 hex characters")


def _required_string(value: dict[object, object], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item.strip():
        raise ValueError(f"manifest field {key!r} must be a non-empty string")
    return item.strip()


def _required_int(value: dict[object, object], key: str) -> int:
    item = value.get(key)
    if not isinstance(item, int) or isinstance(item, bool):
        raise ValueError(f"manifest field {key!r} must be an integer")
    return item


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="validate without writing files")
    parser.add_argument(
        "--verify-existing",
        action="store_true",
        help="validate files already present under --output without network access",
    )
    args = parser.parse_args()

    try:
        manifest = load_manifest(args.manifest)
        for document in manifest.documents:
            raw = (
                verify_existing(document, args.output)
                if args.verify_existing
                else fetch(document)
            )
            if not args.check and not args.verify_existing:
                args.output.mkdir(parents=True, exist_ok=True)
                (args.output / document.filename).write_bytes(raw)
            action = (
                "verified-existing"
                if args.verify_existing
                else "validated" if args.check else "downloaded"
            )
            print(
                f"{action}: {document.document_id} "
                f"({len(raw)} bytes, sha256={document.sha256})"
            )
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    mode = (
        f"verified under {args.output}"
        if args.verify_existing
        else "check-only" if args.check else f"written to {args.output}"
    )
    print(f"Corpus {manifest.corpus_id}: {len(manifest.documents)} documents {mode}.")
    return 0


if __name__ == "__main__":
    exit_code = main()
    if exit_code:
        raise SystemExit(exit_code)
