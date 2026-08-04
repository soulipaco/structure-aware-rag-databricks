# Public demo implementation plan

> **Implementation status (2026-08-04):** The quality-gate prerequisite is
> complete. The manifest, attribution file, deterministic acquisition/check
> script, eCFR XML extractor, minimal Part 211 fixture, and local public-corpus
> runner are implemented. The three pinned documents have been verified and
> processed locally into 73 sections and 82 indexable chunks. Raw XML remains
> ignored. A reviewed five-question public gold set and exact, bounded one-hop
> CFR citation expansion are also implemented: citation/evidence recall improved
> from 6/10 to 10/10 while both out-of-scope questions still abstain. Exact
> relation edges are now persisted as governed rows, and the notebook path uses
> scope-safe Delta snapshot merges with stale-row deletion while retaining prior
> incremental state. A parameterized five-task Databricks Asset Bundle now
> provisions demo storage, acquires the pinned corpus, ingests it, waits for
> Vector Search, and runs the reviewed evaluation. The bundle has now completed
> successfully on Databricks Free Edition: 82 chunk rows, 60 relation rows, an
> online delta-sync index, and a live improvement from 2/5 questions and 7/10
> citation/evidence recall to 5/5 and 10/10, with 2/2 abstentions retained.
> Multi-hop traversal beyond one hop and candidate fusion/reranking remain
> outstanding.

## Goal and boundaries

Build a reproducible, public-data demonstration using a point-in-time eCFR subset while preserving the current evidence/retrieval separation. This plan does not assume production-equivalent accuracy and does not authorize a live Databricks mutation. Implementation should proceed locally first, then use parameterized demo-only Databricks resources.

## Exact initial document subset

Use the official eCFR Versioner API with a common point-in-time date of **2026-07-31**:

| Corpus ID | Document | Pinned acquisition URL |
|---|---|---|
| `ecfr-title21-part11-2026-07-31` | 21 CFR Part 11 | `https://www.ecfr.gov/api/versioner/v1/full/2026-07-31/title-21.xml?part=11` |
| `ecfr-title21-part210-2026-07-31` | 21 CFR Part 210 | `https://www.ecfr.gov/api/versioner/v1/full/2026-07-31/title-21.xml?part=210` |
| `ecfr-title21-part211-2026-07-31` | 21 CFR Part 211 | `https://www.ecfr.gov/api/versioner/v1/full/2026-07-31/title-21.xml?part=211` |

Before making these the committed pins, the acquisition test must verify that all three endpoints return the requested part for that date. If any does not, choose the newest common date confirmed by the API and update all IDs, URLs, fixtures, and documentation together. Never mix dates or silently fall back to current content.

## Acquisition and version pinning

Add a small standard-library downloader, for example `scripts/acquire_ecfr_demo.py`, with these properties:

1. Read a committed `data/manifests/ecfr_title21_demo.json` containing corpus ID, URL, title, part, point-in-time date, expected media type, owner, source page, rights URL, and destination.
2. Send a descriptive user agent, fetch sequentially, use timeouts/retries with backoff, and make no more than the three required requests.
3. Reject redirects to CAPTCHA/HTML pages, wrong content types, missing XML root/part labels, mixed dates, or unexpectedly empty payloads.
4. Write atomically into `data/raw/ecfr/title-21/2026-07-31/`, calculate SHA-256 and size, then write a generated lock manifest alongside the ignored raw files.
5. Support `--check` to validate already-downloaded files without network access and `--dry-run` to print intended downloads without writing.
6. Record acquisition time and response metadata, but do not treat mutable headers as the version pin.

The committed manifest pins identity and rights; the generated lock records exact bytes. Hashes should be promoted into the committed manifest only after a maintainer deliberately validates the common point-in-time responses.

## Expected `data/` layout

```text
data/
├── .gitkeep
├── README.md                         # source, rights, reproduction, disclaimer
├── manifests/
│   ├── ecfr_title21_demo.json        # committed acquisition intent/pins
│   └── ecfr_title21_demo.schema.json # committed validation schema
├── raw/                              # ignored; exact API responses
│   └── ecfr/title-21/2026-07-31/
│       ├── part-11.xml
│       ├── part-210.xml
│       ├── part-211.xml
│       └── manifest.lock.json
├── normalized/                       # ignored; deterministic parser output
│   └── ecfr/title-21/2026-07-31/*.jsonl
└── fixtures/                         # committed, minimal rights-labelled test slices
    └── ecfr/
```

The current `.gitignore` ignores all of `data/` except `.gitkeep`; update it narrowly to allow `data/README.md`, `data/manifests/**`, and `data/fixtures/**` while keeping raw and normalized artifacts ignored.

## Rights and attribution

- Do not commit full raw XML by default even though CFR government text is generally reusable. Download by pinned manifest.
- Commit `data/README.md` with OFR/GPO attribution, point-in-time status, source and reuse links, independent/unofficial-project disclaimer, no-legal-advice statement, and regeneration instructions.
- Do not include agency seals or official CFR logos.
- Every derived record must retain corpus ID, title, part, section/paragraph citation, point-in-time date, canonical source URL, raw SHA-256, extractor name/version, and observed source span.
- If response-specific notices contradict the general reuse guidance, stop acquisition and require review.

## Required generic configuration

Add settings without embedding real workspace details:

```text
KB_CORPUS_MANIFEST=./data/manifests/ecfr_title21_demo.json
KB_CORPUS_VERSION=2026-07-31
KB_RELATION_MAX_HOPS=1
KB_RELATION_MAX_NEIGHBORS=3
KB_HIERARCHY_CANDIDATES=8
KB_VECTOR_CANDIDATES=20
KB_RERANK_TOP_K=8
```

Retain existing generic Databricks host/token, Volume, catalog/schema, serving, embedding, and Vector Search variables. Add validation that remote mode rejects placeholder identifiers and that corpus manifest/version agree.

## Ingestion stages

1. **Acquire:** materialize the three pinned XML responses into the raw landing directory.
2. **Discover:** hash and register each response with corpus/version fields; do not infer category from local machine paths.
3. **Plan:** use content hash plus `ecfr_xml` extractor version; preserve prior state entries across skipped runs.
4. **Parse:** convert XML hierarchy into sections, paragraphs, notes, authorities, source/amendment notes, and observed citations.
5. **Validate:** check expected title/part, unique stable node IDs, non-empty text, hierarchy consistency, citation grammar, and normalized-to-raw traceability.
6. **Normalize:** write deterministic JSONL with one node per structural unit. No LLM is needed for structure or legal citation parsing.
7. **Resolve relationships:** map exact citations inside the selected three-part corpus; retain out-of-corpus citations as unresolved with their observed text.
8. **Author/chunk:** create evidence-bearing documents and heading-bounded chunks with stable CFR breadcrumbs and lineage.
9. **Enrich:** optionally generate descriptions, concise retrieval examples, and summaries; keep them retrieval-only and run the grounding gate.
10. **Persist/index:** Delta `MERGE` by `chunk_id` within corpus scope, delete/tombstone stale chunks deliberately, then synchronize the Vector Search index.
11. **Evaluate:** run local vector/keyword baseline, hierarchy expansion, and relationship-aware variants against the same gold set.

## XML parsing and normalization expectations

Implement `EcfrXmlExtractor` with the standard library's safe XML facilities unless a small dependency is justified. It should:

- preserve official labels and ordering for part, subpart, section, paragraph, appendix, authority, source, and editorial/amendment notes;
- derive stable IDs from observed CFR citations plus the corpus version, not from display text alone;
- keep paragraph markers such as `(a)(1)(i)` in both citation and breadcrumb;
- preserve tables/lists as structured content when the XML exposes them; do not flatten them into ambiguous prose;
- store raw XML element path and a deterministic text-span hash for auditability;
- extract hyperlinks/citations as observed relationship candidates with source node, target citation, mention text, and relation type;
- distinguish legal content from navigation/enhanced-site chrome;
- emit null/empty optional fields when an element is absent; never ask an LLM to invent authority, scope, date, or relationship metadata;
- include tests against a hand-checked minimal fixture for each part and malformed/ambiguous cases.

## Evidence and relationship metadata

Extend contracts minimally with generic fields rather than CFR-only logic in retrieval:

```text
corpus_id, corpus_version, source_owner, canonical_url, raw_sha256
node_id, node_type, citation, parent_node_id, sibling_order
observed_authority, observed_source_note, observed_amendment_note
relation_id, relation_type, mention_text, target_citation
target_node_id, resolution_status, resolution_method, confidence
```

Only `target_node_id` and resolved confidence are derived. The citation and mention are observed evidence. Keep out-of-corpus and ambiguous relationships unresolved.

## Chunking and enrichment

- Chunk on XML structural boundaries before size limits. A paragraph should not cross a section boundary.
- Use breadcrumb text such as `21 CFR Part 211 > Subpart D—Equipment > §211.68 > (b)` in `retrieval_text`, while `evidence_text` remains the regulation text.
- Attach `parent_node_id` explicitly rather than reconstructing the public demo solely from string delimiters.
- For long paragraphs, split on subordinate paragraphs/list items, then sentences as a last resort. Record all source node IDs and overlap provenance.
- Batch enrichment only among adjacent nodes within one section. Do not merge evidence from different cited sections into a single quotable chunk.
- Generated descriptions, summaries, keywords, and example questions must retain model/prompt version, source node IDs, grounding verdict, and retrieval-only status.
- Keep unsupported generations non-indexable and preserve observed chunks when the model omits content.

## Vector/AI Search integration

1. Fix the Databricks write path first: implement real Delta `MERGE`, not overwrite, and scope stale-row handling to this corpus/version.
2. Index `retrieval_text`; return `evidence_text`, citation, canonical URL, hierarchy IDs, relation IDs, groundedness, derivation, corpus ID/version, and scope columns.
3. Create a triggered delta-sync index with CDF enabled and retention long enough for the demo cadence.
4. Validate the embedded source column, endpoint/index existence, row counts, and post-sync freshness without printing sensitive identifiers.
5. Keep the local index as the offline baseline. Do not compare raw cosine scores across backends; calibrate thresholds separately on the gold set.

## PageIndex/hierarchical integration

Do not label the current breadcrumb expansion as PageIndex. Introduce a generic `HierarchicalRetriever` protocol that accepts a query/scope and returns node candidates with path, score, and rationale.

Initial implementation:

1. Build an explicit in-memory/Delta node table from `node_id`, `parent_node_id`, ordering, title, optional generated description, and source citation.
2. Retrieve likely nodes from deterministic title/description search and navigate parent/child paths within a bounded budget.
3. Keep parent expansion for interpretation separate from candidate generation and separate from citation evidence.
4. Add a future `PageIndexAdapter` only if the external library/API is selected, licensed, and testable. The adapter must produce the same candidate contract.

This makes hierarchical retrieval an independent, measurable path instead of a post-processing label.

## Candidate and context merging

Use three candidate sources:

- vector candidates over `retrieval_text`;
- hierarchical node candidates over titles/descriptions/paths;
- bounded relationship neighbors from exact resolved citations.

Normalize by rank rather than raw score and start with reciprocal-rank fusion using a documented constant. Deduplicate on `chunk_id`/`node_id`, retain source-path contributions, and apply a lightweight evidence-aware reranker only after baseline evaluation. Then:

1. filter by corpus/version/project/collection before candidate return;
2. cap relationship traversal at one hop and three neighbors initially;
3. prefer exact cited target nodes over broad document matches;
4. budget primary evidence first, then parent context, then relationship context;
5. label every attached context block by its role and cite only the source nodes actually used;
6. abstain when no candidate clears its calibrated path threshold or required referenced evidence is outside the corpus.

## Evaluation dataset and metrics

Commit a manually reviewed `tests/golden/ecfr_title21_demo.jsonl`. Start with approximately 30 questions:

- 8 single-section factual;
- 6 parent-context;
- 6 one-hop citation/reference;
- 4 multi-hop/path-dependent;
- 6 intentionally missing, ambiguous, or outside-corpus.

Each record should include query ID, query, corpus version, expected node/document IDs, required evidence substrings or hashes, acceptable relationship path, forbidden unsupported claims, and answerability.

Report:

- document and node hit rate at K;
- MRR and nDCG@K;
- evidence recall and evidence precision;
- relationship-path accuracy for one-hop/multi-hop questions;
- parent-context success rate;
- abstention recall and false-answer rate;
- citation correctness and source-span coverage;
- answer faithfulness/unsupported-claim rate for an optional answer generator;
- context tokens and latency, separated by local and Databricks backends.

Compare at least: flat local baseline, vector-only, vector + parent expansion, and vector + independent hierarchy + relationship edges. Publish measured values only after running the pinned corpus.

## Gold-question authoring procedure

1. Two passes over the normalized nodes: one author writes questions/expected evidence; a second review verifies exact source support and path.
2. Use stable citations, not page numbers from rendered PDFs.
3. Include paraphrases that do not repeat section vocabulary to expose lexical gaps.
4. Include near-neighbor distractors in the same part.
5. Mark legal-interpretation questions unanswerable unless the selected text directly supplies the conclusion.
6. Keep gold answers short and evidence-focused; do not use LLM-generated answers as ground truth.

## Databricks demo resources

Use a dedicated generic demo catalog/schema and least-privilege identity:

- one Unity Catalog Volume for raw, normalized, authored, state, and manifest paths;
- one Delta table for nodes/chunks and optionally one for relationship edges;
- one processing log and one retrieval log table;
- one small serverless/job compute target for ingestion;
- one embedding model serving endpoint;
- one Vector Search endpoint and triggered delta-sync index;
- optionally one LLM serving endpoint for retrieval-aid enrichment and answer evaluation;
- secret scope or environment injection for credentials—never notebook literals;
- a Databricks Asset Bundle with dev target, parameterized names, dry-run instructions, and teardown.

No production workspace, source system, or private catalog should be used for the public demo.

## Local validations

Required before any remote run:

```text
python scripts/acquire_ecfr_demo.py --check
python -m pytest -q --cov=structured_kb --cov-report=term-missing
python -m ruff check src tests scripts
python -m mypy src scripts
python -m compileall -q src notebooks pipelines scripts tests
python pipelines/run_local_demo.py --corpus-manifest data/manifests/ecfr_title21_demo.json
```

Also validate manifest schema, XML hierarchy/unique IDs, no mixed corpus dates, normalized-to-raw hashes, citation resolution precision on the fixture, no broken Markdown links, no absolute/private paths, no tracked raw data, and a secret scan over the eventual Git history.

## Safe screenshots and diagrams

Captured and reviewed:

- Successful five-task Databricks workflow, stored as
  `docs/assets/databricks-five-task-success.png`. The image contains generic
  task names and success states only; workspace URLs, identities, and resource
  IDs are outside the frame.
- Governed Delta table and Vector Search state, stored as
  `docs/assets/databricks-governed-state.png` and generated from authenticated
  CLI metadata with all identifiers omitted.
- Baseline-versus-exact-edge live evaluation, stored as
  `docs/assets/databricks-live-evaluation.png` and generated from the successful
  job output with the reviewed-set denominator and limitation retained.
- Reviewed one-hop Part 211 definitions trace, stored as
  `docs/assets/ecfr-one-hop-retrieval-trace.png`. It distinguishes the vector
  hit, observed exact edge, and separately citable source evidence.

Remaining captures:

1. A generated architecture diagram using only generic resource names and public eCFR labels.
2. A Volume directory view showing the three public filenames and manifest—no workspace URL or user identity.
3. A Delta query showing counts by part, node type, derivation, and groundedness—no full text needed.
4. Vector index status with the embedded column and row count, cropped to remove workspace identifiers.
5. One retrieval trace showing vector candidate, parent path, citation edge, final evidence, and stable public URLs.
6. A benchmark chart comparing the four retrieval configurations with confidence intervals or question counts.
7. An abstention example for an out-of-corpus reference.

Every screenshot should be recreated in the demo workspace, inspected for URLs/IDs/tokens, and stored without EXIF or hidden source content.

## Implementation sequence and dependencies

| Order | Task | Depends on | Exit condition |
|---:|---|---|---|
| 1 | Make CI green and align supported Python/tool versions. | None | Tests, Ruff, mypy, and package install pass in the declared matrix. |
| 2 | Correct Delta merge and notebook state persistence; add unit tests. | 1 | Sequential incremental-run test passes; notebook no longer overwrites the shared table. |
| 3 | Add manifest schema, data README/attribution, and dry-run/check-only acquisition script. | 1 | Three URLs validate without downloading in dry-run; manifest validation passes. |
| 4 | Implement `EcfrXmlExtractor` and minimal committed fixtures. | 3 | Hand-checked hierarchy, citations, and null evidence fields match expected contracts. |
| 5 | Acquire the pinned subset locally and generate normalized artifacts. | 3–4 | Common date, hashes, IDs, and counts validate; raw remains ignored. |
| 6 | Persist explicit hierarchy and typed relation edges. | 4–5 | Exact known citations resolve; ambiguous/out-of-corpus citations remain unresolved. |
| 7 | Author the initial gold set and flat/vector baselines. | 5–6 | Reviewed questions run locally with per-query outcomes. |
| 8 | Add independent hierarchical retrieval and bounded relation expansion. | 6–7 | Candidate sources and paths are logged; ablation metrics can be compared. |
| 9 | Add candidate fusion and optional reranking. | 7–8 | Improvement is measured; regressions in abstention/evidence precision are visible. |
| 10 | Package demo-only Databricks resources and run safe smoke/evaluation. | 2, 5, 7–9 | Row/index reconciliation and public gold report succeed in the demo workspace. |
| 11 | Capture safe visuals and revise README/LinkedIn narrative. | 10 | Claims map to published commands, corpus version, and measured results. |

## First task for the next Codex session

**Capture sanitized portfolio evidence and revise the public narrative.** The
isolated bundle smoke test now passes. Capture the five-task success graph,
scoped row/index reconciliation, and the baseline-versus-edge metric block;
crop workspace identity, URLs, resource IDs, and unrelated catalog names.
