# Roadmap — what is deliberately absent

Every item below is **not implemented**. They are listed so a reviewer can tell
the difference between a gap and a claim, and so nothing in the README has to be
read charitably.

Where a contract or extension point already exists, it is named.

---

## Extractors: PDF, DOCX, XLSX, PPTX

**Status:** not implemented. Declared in `extraction.NOT_IMPLEMENTED`.

The planner will happily produce plan entries requesting a `pdf` or `spreadsheet`
extractor, because a real corpus contains those files and pretending otherwise
would hide them. `extraction.missing()` reports the gap before a run starts and
the pipeline logs a warning naming the affected types.

Markdown, delimited, and JSON are implemented because they cover the structural
patterns that matter — nested headings, tabular data, nested key paths — without a
dependency that cannot be exercised offline.

**To close:** implement `BaseExtractor` for each, register it, and declare its
`supports` set so unmet capabilities keep surfacing as warnings. Each brings a
heavy dependency (`pypdf`, `python-docx`, `openpyxl`, `python-pptx`), which is why
they are optional extras rather than core.

## OCR

**Status:** not implemented. Requested by the planner, never satisfied.

`ExtractionCapabilities.ocr` is resolved for scanned-document categories and
`ExtractionResult.ocr_used` / `DocumentProvenance.ocr_used` carry it through the
whole contract chain. Quality validation already warns when OCR was used, because
OCR'd numbers need spot-checking before they are relied on.

The plumbing is complete; no extractor sets the flag.

**To close:** an OCR-capable extractor. The contract needs no change.

## Parent/child section ids

**Status:** `Section.parent_section_id` exists on the contract and is not
populated by any extractor.

Hierarchy is carried by `level` and `heading_path` instead, and `SectionTree`
derives parent, sibling, and descendant relationships from breadcrumbs alone. That
is sufficient for everything currently built, including hierarchical expansion.

**Left in place deliberately** — an explicit id would make cross-document
parent/child links possible, which breadcrumbs cannot express. Until something
needs that, populating it would be a field nothing reads.

## Multi-hop retrieval over reference edges

**Status:** exact CFR edges are persisted and traversed for one bounded hop.

The public path parses explicit section-symbol citations, resolves only exact
in-corpus targets, stores resolved and unresolved edge rows, and adds target
chunks as separately citable evidence before optional hierarchy expansion uses
the remaining budget. The reviewed public set measures the improvement and
confirms that abstention does not regress.

The older synthetic document-title graph is still metadata-only; the measured
traversal path currently applies to explicit CFR citations rather than inferring
general document semantics.

**Still open:** traversal beyond one hop, cycle guards for general graphs,
candidate fusion across independent vector/hierarchy/graph sources, and applying
the same mechanism to non-CFR document-title relationships.

## Reference resolution beyond exact title matching

**Status:** implemented conservatively.

`resolve()` matches on normalised titles and stems, and leaves anything ambiguous
unresolved. On the synthetic corpus that resolves 3 of 5 candidates — the two it
declines include a deliberately dangling mention of a document that does not
exist. A wrong edge sends context assembly to an unrelated document with full
confidence, so the bias is intentional.

**To close:** embedding-similarity matching against document titles and first
sections, with a confidence score on each edge. Requires deciding what confidence
is high enough to act on — which is why it is not a quick win.

## Reranking

**Status:** not implemented.

Retrieval takes the index's ranking, applies a threshold, and budgets in rank
order. There is no cross-encoder or LLM reranking pass.

The evaluation harness measures MRR precisely so the need can be demonstrated
before the complexity is added. The current synthetic fixture has MRR 1.000;
the small public set is reported separately. Neither provides evidence that a
reranker improves the measured outcome, so adding one now would be unjustifiable.

**To close:** a `Reranker` protocol between search and budgeting. `SearchHit`
already carries the full row, so a reranker has what it needs.

## Query expansion

**Status:** not implemented.

Could address future lexical or semantic gaps, but no current reviewed result
demonstrates that it would improve the measured outcome. An embedding backend
addresses semantic mismatch more directly and avoids a query-rewriting step whose
output would also need to be verified.

## Streaming and scheduled ingestion

**Status:** batch only.

`pipeline.run()` processes a landing zone once. Incrementality comes from content
hashes and extractor versions, so scheduled re-runs are already cheap — an
unchanged corpus does no work.

**To close:** file-arrival triggering. The `SourceConnector.transfer()` signature
already accepts and returns a `cursor` for exactly this.

## Access control and row-level security

**Status:** logical scoping only.

`project_id` and `collection_id` are enforced as index filters, so a query cannot
retrieve another collection's content. That is isolation between collections, not
authorisation of the caller — the pipeline has no concept of a user identity.

Any real deployment needs Unity Catalog grants on the tables and volumes, and a
retrieval caller that resolves the user's permitted collections before building a
`RetrievalScope`.

## A public demonstration corpus

**Status:** implemented with a date-pinned public eCFR subset.

The demonstration uses 21 CFR Parts 11, 210, and 211 as of 2026-07-31. The
committed manifest records official source URLs, checksums, attribution, and
reuse guidance; raw XML remains ignored. The XML extractor preserves regulatory
hierarchy and exact section citations, while the reviewed gold set covers five
in-scope and two out-of-scope questions.

The same corpus has completed locally and on Databricks Free Edition. The live
run produced 82 governed chunks, 60 relationship rows, an online 82-row
delta-sync index, and the metrics reported in the README.

**Still open:** expand the manually reviewed gold set and add a second public
domain with different document structure before making broader accuracy claims.

## Answer-quality evaluation

**Status:** retrieval is measured; generation is not.

`evaluation.py` measures whether the right evidence was retrieved. Whether a
downstream model then uses it correctly — and respects the `quotable: no` marking —
needs a judged evaluation with a different harness.

`assemble_context()` emits the provenance labels that make such a check possible:
a grader can verify that quoted text came from a chunk marked quotable.

---

## Not planned

Stated so their absence reads as a decision:

- **A vector database of its own.** The index is a projection of a Delta table. If
  the table is not authoritative, lineage stops being answerable.
- **Prompt-driven schema inference.** The stage contracts are code. A pipeline
  whose data contract is decided by a model at runtime cannot be tested.
- **Storing generated text as evidence.** The point of the two-field split. No
  configuration flag will collapse it.
