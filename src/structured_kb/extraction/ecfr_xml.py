"""Structure-preserving extractor for date-pinned eCFR XML parts."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from ..contracts import ExtractionResult, PlanEntry, Section, sha256_text, stable_id
from .base import BaseExtractor, register

_SPACE = re.compile(r"\s+")


class EcfrXmlExtractor(BaseExtractor):
    """Extract CFR sections while preserving official hierarchy and citations."""

    name = "ecfr_xml"
    version = "1.0"

    def extract(self, path: str, entry: PlanEntry) -> ExtractionResult:
        raw = Path(path).read_bytes()
        result = self._result(path, entry)

        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            result.warnings.append(f"invalid eCFR XML: {exc}")
            result.confidence = 0.0
            return result

        if root.tag != "DIV5" or root.attrib.get("TYPE") != "PART":
            result.warnings.append("expected an eCFR DIV5 element with TYPE=PART")
            result.confidence = 0.0
            return result

        part = root.attrib.get("N", "").strip()
        if not part:
            result.warnings.append("eCFR part number is missing")
            result.confidence = 0.0
            return result

        part_title = _text(root.find("HEAD")) or f"21 CFR Part {part}"
        full_text: list[str] = []
        node_metadata: list[dict[str, str | int | None]] = []
        section_index = 0

        for subpart, section_element in _section_elements(root):
            title = _text(section_element.find("HEAD"))
            citation = _citation(section_element, part)
            content = "\n\n".join(
                value
                for child in section_element
                if child.tag != "HEAD"
                if (value := _text(child))
            )
            if not content:
                result.warnings.append(f"section {citation} contains no text")
                continue

            subpart_title = _text(subpart.find("HEAD")) if subpart is not None else ""
            breadcrumb = " > ".join(
                value for value in (part_title, subpart_title, title or citation) if value
            )
            parent_id = (
                stable_id(entry.source_id, "subpart", subpart.attrib.get("N", subpart_title))
                if subpart is not None
                else stable_id(entry.source_id, "part", part)
            )
            section_id = stable_id(entry.source_id, citation)
            result.sections.append(
                Section(
                    section_id=section_id,
                    title=title or citation,
                    content=content,
                    source_location=f"ecfr:{citation}",
                    level=3 if subpart is not None else 2,
                    heading_path=breadcrumb,
                    parent_section_id=parent_id,
                    tags=["ecfr", "title-21", f"part-{part}"],
                )
            )
            node_metadata.append(
                {
                    "node_id": section_id,
                    "node_type": "section",
                    "citation": citation,
                    "parent_node_id": parent_id,
                    "sibling_order": section_index,
                    "source_location": f"ecfr:{citation}",
                    "text_sha256": sha256_text(content),
                }
            )
            full_text.extend((title or citation, content))
            section_index += 1

        for label, tag in (("Authority", "AUTH"), ("Source", "SOURCE")):
            value = _text(root.find(tag))
            if value:
                result.metadata[label.lower()] = value

        result.text = "\n\n".join(full_text)
        result.metadata.update(
            {
                "corpus": "ecfr",
                "corpus_version": _corpus_version(entry.file_name),
                "title_number": 21,
                "part_number": part,
                "part_title": part_title,
                "hierarchy": _hierarchy(root),
                "nodes": node_metadata,
                "raw_sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
        if not result.sections:
            result.warnings.append("no eCFR SECTION nodes found")
            result.confidence = 0.0
        else:
            result.confidence = 1.0
        return result


def _section_elements(root: ET.Element) -> list[tuple[ET.Element | None, ET.Element]]:
    found: list[tuple[ET.Element | None, ET.Element]] = []
    nested_ids: set[int] = set()
    for subpart in root.findall("DIV6"):
        for section in subpart.iter("DIV8"):
            if section.attrib.get("TYPE") == "SECTION":
                found.append((subpart, section))
                nested_ids.add(id(section))
    for section in root.iter("DIV8"):
        if section.attrib.get("TYPE") == "SECTION" and id(section) not in nested_ids:
            found.append((None, section))
    return found


def _citation(element: ET.Element, part: str) -> str:
    metadata = _hierarchy(element)
    citation = metadata.get("citation")
    if isinstance(citation, str) and citation.strip():
        return citation.strip()
    number = element.attrib.get("N", "").strip()
    return f"21 CFR {number or part}"


def _hierarchy(element: ET.Element) -> dict[str, object]:
    raw = element.attrib.get("hierarchy_metadata", "")
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return _SPACE.sub(" ", "".join(element.itertext())).strip()


def _corpus_version(file_name: str) -> str:
    match = re.search(r"(\d{4}-\d{2}-\d{2})", file_name)
    return match.group(1) if match else ""


register("ecfr_xml", EcfrXmlExtractor)
