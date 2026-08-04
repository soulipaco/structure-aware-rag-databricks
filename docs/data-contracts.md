# Data contracts

Every stage consumes and returns one of the dataclasses in
[`contracts.py`](../src/structured_kb/contracts.py). Keeping them in one module
makes two things explicit that notebook-driven pipelines lose: where a value came
from, and whether evidence for it was actually found.

Nothing in the contract layer imports Spark, Databricks, or a model SDK.

---

## Provenance vocabulary

### `Derivation`

| Value | Meaning | Quotable? |
|---|---|---|
| `observed` | Read verbatim from the source document | **Yes** |
| `deterministic` | Computed by rule from observed values | Yes, as a derived value |
| `llm_generated` | Produced by a language model | **No** — paraphrase only |

The distinction is enforced, not advisory: `RetrievedChunk.is_quotable` requires
`observed` *and* a passing groundedness verdict, and
`assemble_context()` renders `quotable: no — paraphrase only` in the prompt so
the downstream model is told which text it may attribute to the corpus.

### `Groundedness`

| Value | Meaning | Indexable? |
|---|---|---|
| `grounded` | Fully supported by its source passages | Yes |
| `partial` | Partly supported | Yes |
| `unsupported` | Not supported — failed verification | **No** |
| `not_applicable` | Metadata content; nothing was generated | **No** |

`unsupported` chunks are **written to the table anyway**, with
`indexable = False`. Deleting them would destroy the record of what a model
produced and why it was rejected — which is exactly what you need when
investigating a bad answer.

---

## Stage contracts

### 1. `DiscoveredFile`

| Field | Notes |
|---|---|
| `source_id` | SHA-256 of the landing-zone-relative path, 24 chars. **Path-derived, not content-derived** — an edited file keeps its identity |
| `relative_path` | Path within the landing zone; the join key everywhere |
| `content_hash` | `sha256:…`, streamed. Half of the incremental check |
| `category`, `source_group` | Resolved from folder location |
| `enabled`, `skip_reason` | An unreadable file is recorded as disabled with a reason, not dropped — so it appears in the coverage report instead of vanishing |

### 2. `ExtractionCapabilities` and `PlanEntry`

`ExtractionCapabilities` carries six booleans — `tables`, `sheet_iteration`,
`slide_iteration`, `speaker_notes`, `image_detection`, `ocr` — resolved from
`(category, file_type)`.

`PlanEntry.action` is `extract` or `skip`, and a skip **always** has a
`skip_reason`. `extractor_version` is the other half of the incremental check: a
bump invalidates prior output because the same input now yields different output.

### 3. `Section`, `Table`, `ExtractionResult`

`Section` carries `level`, `heading_path`, and `parent_section_id`. The breadcrumb
is the load-bearing field.

`ExtractionResult` fields that are **evidence-conditioned**:

| Field | Populated when |
|---|---|
| `tables` | The document contains tabular data |
| `images` | The document contains images |
| `ocr_used` | OCR actually ran |
| `warnings` | An extractor limitation or an unmet capability applied |

`Table` carries structured `headers`/`rows` **and** a `markdown` rendering.
Markdown because that is the form a model reads most reliably; structured rows
because deterministic checks need them.

### 4. `QualityReport`

`issues` can fail a document; `warnings` cannot. `status` is
`passed` / `warning` / `failed`, and `score` blends extractor confidence with
observed structural richness.

### 5. `ReferenceSet`

| Field | Notes |
|---|---|
| `unresolved` | Candidate mentions; detection is tuned for recall |
| `resolved` | Confident edges only — `{target_source_id, mention, method}` |
| `evidence_present` | True when either list is non-empty |

A candidate matching zero or several documents stays unresolved. A wrong edge
sends context assembly to an unrelated document with full confidence.

### 6. `DocumentProvenance` and `KbDocument`

The four evidence-conditioned groups, with their explicit empty forms:

| Group | Fields | Empty form |
|---|---|---|
| scope | `category`, `account_id`, `form_id` | `""` |
| source | `source_file`, `source_location`, `document_id`, `section_id` | always present |
| references | `references`, `unresolved_references` | `[]` |
| extraction notes | `extraction_method`, `ocr_used`, `confidence`, `warnings` | `warnings: []` |

Serialised as front matter, never as body prose — see
[architecture.md](architecture.md#stage-7-authoring) for why that decides
retrieval quality.

`unresolved_references` is capped at 10 and `warnings` at 5: diagnostics, not
data.

### 7. `RawChunk`

| Field | Notes |
|---|---|
| `raw_chunk_id` | Stable across runs — derived from document id, index, and text hash. Unstable ids turn every re-run into a full re-index |
| `heading_path` | The breadcrumb. Supplies the context a bare sentence lacks, and is the key for rebuilding the section tree |
| `indexable` | False for metadata content |
| `scope` | `project_id`, `collection_id`, `category`, `account_id`, `form_id` |

### 8. `KnowledgeChunk`

The central record. Three text fields, deliberately distinct:

| Field | Role |
|---|---|
| `evidence_text` | Source-observed prose. **The only quotable text** |
| `retrieval_text` | What gets embedded. May be generated; carries the breadcrumb |
| `summary` | Optional generated gloss for reviewers. Never quoted |

Provenance: `derivation`, `groundedness`, `evidence_present`, `source_ref`
(including `verification_notes` — the specific reasons a section failed the gate),
`confidence`, `model_name`, `model_prompt_version`.

Evidence-conditioned retrieval aids, empty when the source gave no basis:
`keywords`, `example_questions`, `applicable_scenarios`, `summary`.

An empty list here is a real answer meaning "the source gives no basis for
this" — the prompt asks for that explicitly rather than accepting plausible
filler.

### 9. `RetrievedChunk` and `RetrievalResult`

`RetrievedChunk` adds `similarity`, `retrieval_path` (`vector` or `keyword`), and
`expanded_context` — parent/sibling text attached by hierarchical expansion.
Expansion never creates a citation: the attached text is context for reading the
hit, and only the hit is cited.

`RetrievalResult.status` is `found` / `not_found` / `error` / `skipped`, and
`missing_reason` gives a machine-readable explanation for each non-`found` case.
A miss is never silent — silence reads as "nothing relevant exists" and invites
the model to answer from its priors.

`threshold` records the score floor the query was judged against. It is on the
result because the floor is resolved per backend and per path, so a log without it
cannot be interpreted. `low_confidence` is relative to it, not to a fixed number.

---

## Table: `knowledge_chunks`

Written by `KnowledgeChunk.to_index_row()`. Lists become JSON strings because
vector indexes filter on scalars.

| Column | Type | Synced to index | Notes |
|---|---|---|---|
| `chunk_id` | string | yes | Primary key |
| `document_id` | string | yes | |
| `title` | string | yes | |
| `evidence_text` | string | yes | Quotable source text |
| `retrieval_text` | string | yes | **The embedded column** |
| `heading_path` | string | yes | Breadcrumb |
| `derivation` | string | yes | |
| `groundedness` | string | yes | |
| `evidence_present` | boolean | yes | |
| `source_ref_json` | string | yes | Document, heading, source chunk ids, verification notes |
| `confidence` | double | yes | |
| `model_name` | string | no | |
| `model_prompt_version` | string | no | A prompt change makes prior output stale |
| `keywords_json` | string | yes | |
| `example_questions_json` | string | yes | |
| `applicable_scenarios_json` | string | no | |
| `summary` | string | no | |
| `project_id` | string | yes | Isolation filter |
| `collection_id` | string | yes | Isolation filter |
| `category` | string | yes | Optional filter |
| `chunk_order` | int | yes | |
| `token_estimate` | int | no | |
| `indexable` | boolean | yes | Filtered at query time too, in case of a stale index |
| `content_hash` | string | no | Drives merge-vs-skip |

The table requires Change Data Feed for delta-sync, with retention exceeding the
gap between syncs. With triggered syncs weeks apart, the default window expires
and the incremental sync fails until the index is recreated.

Writes treat the current project/collection as a complete snapshot. Delta
`MERGE` updates matching keys, inserts new keys, and deletes rows absent from the
source only when both `project_id` and `collection_id` match. Adjacent scopes in
the same table are never replacement targets.

---

## Table: `relation_edges`

Exact, observed CFR citations are persisted separately from chunk text. One
long target section may have multiple target chunks and therefore multiple
resolved edge rows; each target remains independently citable.

| Column | Type | Notes |
|---|---|---|
| `edge_id` | string | Deterministic primary key |
| `project_id` | string | Isolation scope |
| `collection_id` | string | Isolation scope |
| `source_document_id` | string | Source KB document |
| `source_node_id` | string | Source chunk carrying the observed mention |
| `source_citation` | string | Canonical source CFR section |
| `target_document_id` | string | Empty unless uniquely resolved |
| `target_node_id` | string | Independently citable target chunk |
| `target_citation` | string | Canonical observed target |
| `observed_mention` | string | Exact parsed section number |
| `relation_type` | string | `cfr_section_reference` |
| `resolution_status` | string | `resolved`, `ambiguous`, or `out_of_corpus` |
| `corpus_version` | string | Pinned point-in-time date |
| `content_hash` | string | Drives idempotent merge behavior |

The table uses the same scope-safe snapshot merge contract as
`knowledge_chunks`. Reprocessing a source replaces only that source document's
edges locally; the complete notebook snapshot removes stale rows only inside
the active project/collection.

---

## Telemetry tables

`processing_logs` — `log_id`, `batch_id`, `project_id`, `collection_id`, `stage`,
`level`, `message`, `source_id`, `document_id`, `duration_ms`, `created_at`.

`retrieval_logs` — the query, `status`, `retrieval_path`, `top_k`,
`similarity_threshold`, `candidates`, `included`, `max_similarity`,
`context_tokens`, `expanded`, `dropped_by_budget`.

Both carry ids, scores, and counts only. No document text, so telemetry never
becomes a second copy of the corpus under a weaker access policy.
