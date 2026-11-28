<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/structure-aware-rag-banner.png">
    <img src="docs/assets/structure-aware-rag-banner.png" alt="An illustration of the pipeline from governed documents to cited evidence: a document with a nested section tree, under a governance shield, becomes rows in a table, the rows become a graph of linked sections, and the graph feeds three evidence cards that each keep their place in the tree, ending at a verified shield. The point is that structure and provenance survive every step." width="100%">
  </picture>
</p>

<h1 align="center">Structure-Aware RAG on Databricks</h1>

<h3 align="center">Retrieval over regulations that keeps each passage in its section and returns the source text, cited.</h3>
<p align="center"><em>A model may rewrite a passage to make it easier to find; only the document's own words are ever returned as evidence.</em></p>

<p align="center"><a href="#quick-start"><b>Run it locally, no workspace needed</b></a> &nbsp;·&nbsp; <a href="#live-evaluation"><b>Check the live Databricks evidence</b></a></p>

<p align="center">
  <a href="https://github.com/soulipaco/structure-aware-rag-databricks/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/soulipaco/structure-aware-rag-databricks/ci.yml?branch=main&style=flat-square&label=CI&labelColor=1e2a32" alt="CI status"></a>
  <a href="https://github.com/soulipaco/structure-aware-rag-databricks/releases"><img src="https://img.shields.io/github/v/release/soulipaco/structure-aware-rag-databricks?style=flat-square&labelColor=1e2a32&color=3a6ea5" alt="Latest release"></a>
  <a href="tests"><img src="https://img.shields.io/badge/tests-200_passing-3a6ea5?style=flat-square&labelColor=1e2a32" alt="200 tests passing"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/coverage-83%25-3a6ea5?style=flat-square&labelColor=1e2a32" alt="83% coverage"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.10+-3a6ea5?style=flat-square&logo=python&logoColor=white&labelColor=1e2a32" alt="Python 3.10+"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-3a6ea5?style=flat-square&labelColor=1e2a32" alt="MIT licence"></a>
</p>

<p align="center"><sub><a href="#how-it-works">How it works</a> · <a href="#live-databricks-proof">Deployment proof</a> · <a href="#what-it-does">Architecture</a> · <a href="#design-decisions-worth-defending">Design decisions</a> · <a href="#documentation">Documentation</a></sub></p>

**A portfolio-grade document intelligence pipeline that preserves the two things
chunk-and-embed throws away: document structure and evidence provenance.**

<table>
  <tr>
    <td width="33%" valign="top"><b>Executed</b><br><sub>A five-task serverless Asset Bundle on Databricks Free Edition over pinned 21 CFR Parts 11, 210 and 211: 82 governed chunk rows, 60 relation rows, a delta-sync Vector Search index. Live, exact CFR edges took the reviewed set from 2/5 to 5/5 questions and from 7/10 to 10/10 citation and evidence recall, with 2/2 abstentions kept. 200 service-free tests in CI.</sub></td>
    <td width="34%" valign="top"><b>Not executed, and it says so</b><br><sub>Answer generation is not evaluated: retrieval is measured, faithfulness is not. PDF, DOCX, XLSX, PPTX and OCR extraction are roadmap items. Multi-hop traversal, fusion and reranking are not implemented; traversal stops after one exact, resolved CFR edge.</sub></td>
    <td width="33%" valign="top"><b>Not claimed</b><br><sub>Not a production accuracy estimate: the reviewed set is five in-scope and two out-of-scope questions. Not a production retrieval engine: the local index is TF-IDF. Project and collection filters are not a substitute for caller authorization or Unity Catalog grant design.</sub></td>
  </tr>
</table>

## Portfolio snapshot

| Capability | Verifiable result |
|---|---|
| Public corpus | Date-pinned 21 CFR Parts 11, 210, and 211 from eCFR |
| Databricks workflow | Five serverless tasks completed successfully on Free Edition |
| Governed retrieval data | 82 chunks; 60 relation rows (47 resolved, 13 out-of-corpus) |
| Relationship-aware evaluation | 5/5 in-scope passes, 10/10 citation and evidence recall |
| Safety behavior | 2/2 out-of-scope questions correctly abstained |
| Engineering quality | 200 tests, 83% coverage, Ruff, mypy, package and CLI checks |

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/how-it-works-dark.svg">
  <img src="docs/img/how-it-works-light.svg" alt="How a question becomes cited evidence, in five steps. The eCFR XML is parsed with its structure kept: parts, subparts and sections, each with a stable ID, pinned to 2026-07-31. The hierarchy is rebuilt so each chunk carries its heading path and can attach its parent and siblings within budget. Vector search over the retrieval text finds 21 CFR 211.3 above the backend's own score floor. One exact CFR edge, resolved in the pinned corpus, leads from § 211.3 to § 210.3 and stops after that hop. The answer is cited evidence: the document's own words from § 211.3 and § 210.3, each citable on its own. Above the steps, a dashed band says generated text is a retrieval aid, never evidence: every chunk keeps retrieval_text, which is searched, and evidence_text, which may be quoted. Below, governed Delta tables hold knowledge_chunks and relation_edges, and the index syncs from the table; without the edge the baseline stops at the vector hit, returning the pointer in § 211.3 but not the § 210.3 text, and below the score floor it abstains." width="100%">
</picture>

The diagram is drawn by [`docs/brand/build.py`](docs/brand/build.py); its worked
example is read from the reviewed gold set
([`data/evaluation/ecfr_gold.json`](data/evaluation/ecfr_gold.json)) and the
pinned manifest, so it cannot drift from the evaluation below. The full
ten-stage pipeline is under [What it does](#what-it-does).

## Live evaluation

![Live retrieval evaluation on Databricks, as paired bars for the same reviewed eCFR gold set at the calibrated 0.66 Vector Search score floor: vector plus hierarchy passes 2/5 questions with 7/10 citation and 7/10 evidence recall, adding persisted exact CFR edges reaches 5/5, 10/10 and 10/10, and both abstain on 2/2 out-of-scope questions.](docs/assets/databricks-live-evaluation.png)

The same reviewed set ran successfully on Databricks Free Edition with
`databricks-gte-large-en` and a delta-sync Vector Search index. At the calibrated
0.66 score floor, the live baseline produced 2/5 question passes and 7/10
citation/evidence recall; persisted CFR edges improved it to 5/5 and 10/10,
while both configurations abstained on 2/2 out-of-scope questions.

This panel is reproducibly generated from reviewed, authenticated Databricks CLI
output by `scripts/render_portfolio_evidence.py`. It intentionally omits workspace
URLs, user identities, run IDs, endpoint IDs, and storage paths.

## Quick start

Python 3.10 or newer is required. Install the pinned development environment and
run the complete local validation suite:

```bash
python -m pip install --upgrade pip==26.2
python -m pip install -r requirements-dev.txt
python scripts/validate.py
```

For a one-second, service-free walkthrough, run the synthetic pipeline. No
Databricks workspace, model endpoint, or network access is required:

```bash
python pipelines/run_local_demo.py
```

For the real public-data demonstration, acquire the checksum-pinned eCFR subset
and run the same pipeline locally:

```bash
python scripts/acquire_ecfr_demo.py --check
python scripts/acquire_ecfr_demo.py
python pipelines/run_public_demo.py
```

The public corpus contains 21 CFR Parts 11, 210, and 211 as of 2026-07-31.
Complete raw XML stays under ignored `data/raw/`; the repository retains the
official URLs, expected hashes, attribution, and a minimal structural fixture.

The committed public gold set currently contains five in-scope and two
out-of-scope questions. On the deterministic local token-vector index:

| Retrieval configuration | Questions | Citation recall | Evidence recall | Abstention |
|---|---:|---:|---:|---:|
| Vector + hierarchy baseline | 2/5 | 6/10 | 6/10 | 2/2 |
| Baseline + exact one-hop CFR edges | 5/5 | 10/10 | 10/10 | 2/2 |

These are small public-demo results, not production accuracy claims. The
relationship-aware path only follows explicit, exact, in-corpus CFR citations,
adds referenced sections as separately citable evidence, and never traverses
beyond one hop.

## Live Databricks proof

### Successful workflow

<details>
<summary>Open the complete five-task workflow capture</summary>

![The Databricks job graph for the public demo, with all five serverless tasks marked Succeeded in order: bootstrap_demo_storage, verify_pinned_ecfr, extract_and_author, ingest_index_and_verify and evaluate_public_retrieval.](docs/assets/databricks-five-task-success.png)

</details>

The portfolio-safe capture shows the complete serverless workflow
succeeding: storage bootstrap, pinned-corpus verification, extraction and
authoring, governed Delta ingestion plus index verification, and live retrieval
evaluation. Workspace URLs, identities, resource IDs, and private data are
excluded from the image.

### Governed tables and index

![Governed Databricks state after the public-demo run: 82 knowledge-chunk rows in managed Delta, 60 relation edges (47 resolved, 13 out-of-corpus) and 82 indexed rows matching the chunk table, with a ready delta-sync Vector Search index that embeds retrieval_text and is keyed on chunk_id.](docs/assets/databricks-governed-state.png)

### How the exact one-hop path changes the evidence

![A one-hop retrieval trace for the reviewed question about which definitions apply to Part 211: the vector hit is 21 CFR 211.3, which points to § 210.3; the exact edge § 211.3 to § 210.3 is resolved in the pinned corpus; 21 CFR 210.3 is added as separate source evidence, so the baseline is partial and the exact-edge path passes.](docs/assets/ecfr-one-hop-retrieval-trace.png)

For the reviewed Part 211 definitions question, the vector hit correctly finds
the pointer in `21 CFR 211.3`. The baseline stops there. The relationship-aware
path resolves the observed `§ 210.3` citation against the pinned corpus and adds
`21 CFR 210.3` as a separate, citable evidence chunk. Generated text is not used
as evidence, and traversal stops after the single exact edge.

Those citations are also written as governed `relation_edges` rows containing
source/target node IDs, the observed mention, corpus version, resolution status,
and a deterministic content hash. The Databricks notebook writes both chunks
and edges with scope-safe Delta snapshot merges: stale rows are deleted only
inside the active project and collection, never by overwriting the shared table.

---

## The problem

Here is a real paragraph from a service-desk procedure, and the chunk a
fixed-window splitter produces from it:

> Targets are suspended while a request is waiting on information from the
> requester. Time spent in the waiting state does not count toward the 8
> business hour target.

Retrieved on its own, this chunk is **unsearchable and unsafe**.

Unsearchable, because it never says what it is about. It does not contain
"response target", "SLA", or "escalation" — the words someone would actually
type. Embed it and you get a vector for a sentence about suspension, floating
free of the thing being suspended.

Unsafe, because the 8-hour target it qualifies is defined in the *parent*
section. An agent who retrieves only this chunk knows there is an exception but
not what it is an exception to.

Now the same chunk with its heading breadcrumb and its parent attached:

```
Response Targets > Exceptions to Response Targets
  Targets are suspended while a request is waiting on information from the
  requester. Time spent in the waiting state does not count toward the 8
  business hour target.

  surrounding context:
  [Response Targets]
  Standard requests receive a first response within 8 business hours. The clock
  starts when the request is acknowledged in the queue, not when it is submitted.
```

Same text. Now findable, and now correct. That difference is what this project
is about, and the demo prints exactly this.

The second problem is quieter. Once a language model rewrites a passage to make
it more retrievable, **which text is the evidence?** If the rewrite is what gets
returned, the system is citing the model to itself. Getting that boundary wrong
does not produce errors — it produces confident, fluent, unfalsifiable answers.

---

## What it does

```
upstream source
    │
    ▼
governed landing zone ──────────── stable identity, auditable point-in-time state
    │
    ├─ 1  discover ─────────────── catalogue, classify, content-hash
    ├─ 2  plan ─────────────────── per-file capabilities; skips carry reasons
    ├─ 3  extract ──────────────── file-aware; one output contract
    ├─ 4  validate ─────────────── deterministic checks, before model spend
    ├─ 5  detect references ────── cross-document candidates
    ├─ 6  resolve references ───── corpus-wide; ambiguity stays unresolved
    ├─ 7  author ───────────────── provenance to front matter, prose to body
    ├─ 8  chunk ────────────────── heading-bounded, breadcrumb-carrying
    ├─ 9  enrich ───────────────── model normalisation behind a verified gate
    └─ 10 index ────────────────── merge to table, sync index from table
              │
              ▼
    retrieval ──────────────────── semantic search + hierarchical expansion
              │
              ▼
    context assembly ───────────── cited, provenance-labelled, budgeted
```

### Two rules run through all of it

**1. Generated text is a retrieval aid, never evidence.**

Every chunk carries two text fields. `retrieval_text` is what gets embedded — it
may be model-written and it carries the breadcrumb, because its only job is
matching a query. `evidence_text` is the document's own words, and it is the only
thing that may be quoted. When a model rewrites a passage, the rewrite becomes
retrieval text and the original stays as evidence. The chunk gets easier to find
without the rewrite ever becoming what the document said.

The gate is **verified, not trusted**. A model's self-reported groundedness is a
claim; `verify_grounding()` checks the generated text against its source
independently — every number, amount, and identifier must survive, and vocabulary
must overlap — and the weaker of claimed and measured wins. A section that
changes `500 EUR` to `9999 EUR` is marked unsupported and never reaches the
index, no matter how confidently it was labelled.

**2. Semantic search and hierarchical expansion are complementary.**

Search finds candidates; it is indifferent to document structure. Expansion
repairs context by walking the section tree rebuilt from chunk breadcrumbs, and
attaching the parent and siblings within budget. Search alone returns fragments
missing their conditions. Expansion alone has nowhere to start.

---

## What the demo prints

<details>
<summary>See abridged local-demo output</summary>

Real output, abridged:

```
  discovered          7 file(s)
  planned             7 to extract, 0 skipped
  authored            7 knowledge-base document(s)
  raw chunks         28
  knowledge chunks   28 (25 indexable)
  references          3 resolved, 2 unresolved candidates
  quality         6 passed, 1 warning

Derivation:            Groundedness:
  observed      28       grounded          25
                         not_applicable     3

Excluded from the index: 3 chunk(s)
  [not_applicable] queue_naming_conventions.md > Scope
  [not_applicable] queue_naming_conventions.md > Source
  [not_applicable] queue_naming_conventions.md > Extraction Notes

procedures/escalation_handling.md
- escalation_handling.md
  - Response Targets
    - Priority Requests
    - Exceptions to Response Targets
    - Tier One
    - Tier Two
```

Then retrieval on the hard query, and the evaluation:

```
Query: 'does time waiting on the requester count toward the response target'
Status: found via vector, 1 chunk(s), ~152 tokens
Threshold in force: 0.15 (from the vector backend), best match 0.67

  hit rate         100.0%   right document retrieved
  MRR               1.000   rank of the right document
  evidence rate    100.0%   expected text present in evidence
  abstention rate  100.0%   correctly returned nothing
  quotable share   100.0%   chunks citable as source evidence
```

</details>

These synthetic results validate the local pipeline contracts; they are not an
accuracy claim. The public eCFR evaluation above is the portfolio comparison,
and [docs/evaluation.md](docs/evaluation.md) describes the denominators and
failure modes each metric is designed to expose.

`abstention rate` is a first-class metric for the same reason. Optimising recall
alone reliably produces a system that never says "I don't know", which scores
well on every other metric and is the dangerous failure mode.

---

## Design decisions worth defending

**A governed landing zone, not reads against the upstream system.** Stable
identity (a document's id survives re-uploads and edits), auditable
point-in-time state (the manifest records the content hash actually processed),
and one access boundary instead of credentials for every source. Transfer is a
connector concern — see [`sources.py`](src/structured_kb/sources.py).

**Provenance in front matter, never in the body.** Body prose becomes chunks, so
an authoring format that writes metadata as `## Source` sections puts a
near-identical block into every document in the corpus. Those blocks then compete
with real content for every query: short, topically generic, and as numerous as
the corpus. The chunker still recognises and excludes them, because migrated
corpora have them — that is what the three `not_applicable` chunks above are.

**The index syncs from the table, not from the pipeline.** The table is
authoritative and the index is a disposable projection. Rebuilding an index never
re-runs a model call, and "why is this in the index?" is a table query.

**The similarity threshold comes from the backend.** Embedding cosine puts a good
match near 0.8; TF-IDF cosine on a short query rarely passes 0.4. A threshold
hard-coded in the retrieval layer is wrong for every backend but the one it was
tuned against — silently returning noise on one and nothing at all on the other.
Each backend declares its own and retrieval asks.

**Skips are decisions, not omissions.** Every skipped file carries a reason. 900
of 1,000 files skipped because content is unchanged is a healthy incremental run;
900 skipped because an extractor is missing is an incident. In a total count
those are identical.

**Retrieval logs record candidates *and* selections.** A log holding only what
was returned cannot distinguish a retrieval miss (nothing relevant found) from a
selection problem (the right chunk ranked fourth, budget cut it at three). Those
have opposite fixes.

**Everything service-dependent sits behind a protocol.** `LLMClient`,
`VectorIndex`, `TableStore`, `SourceConnector` each have a working local
implementation and a Databricks adapter. That is why the pipeline runs offline
and why 200 tests need no workspace — not a testing compromise, a structural
property.

---

## Layout

<details>
<summary>Browse the package and repository map</summary>

```
src/structured_kb/
  contracts.py       stage-to-stage dataclasses; Derivation and Groundedness
  config.py          env-driven settings; placeholder defaults only
  sources.py         landing-zone connectors
  discovery.py       walk, classify, hash, manifest
  planning.py        per-file capabilities, incremental skip, run state
  extraction/        markdown, delimited, json + registry
  quality.py         deterministic checks; issues vs warnings
  relations.py       reference detection and conservative resolution
  authoring.py       front-matter provenance contract
  chunking.py        heading-bounded chunker + SectionTree
  enrichment/        prompts, LLM clients, the verified groundedness gate
  indexing.py        TableStore + VectorIndex (local and Databricks)
  retrieval.py       search, expansion, budget, context assembly
  evaluation.py      hit rate, MRR, evidence rate, abstention rate
  observability.py   processing and retrieval telemetry
  demo.py            synthetic corpus and golden queries
  pipeline.py        orchestration
  cli.py             demo / discover / config / query

notebooks/           Databricks source-format notebooks (no output cells)
pipelines/           run_local_demo.py
tests/               200 tests, no service dependencies
docs/                architecture, data contracts, retrieval, evaluation, roadmap
```

</details>

---

## Usage

Python 3.10 or newer is required. Python 3.10 is the supported floor because it
matches both the CI matrix and Databricks Runtime 13.3 LTS; CI also exercises
Python 3.12.

```bash
python -m pip install --upgrade pip==26.2
python -m pip install -r requirements-dev.txt

# Exact local equivalent of CI: lint, types, tests with an 82% coverage floor,
# package build, dependency check, compilation, CLI help, and local demo.
python scripts/validate.py

structured-kb discover ./data/landing         # read-only: what would a run do?
structured-kb config                          # resolve and validate settings
structured-kb query ./data/landing "your question"
```

Against a real workspace: copy `.env.example` to `.env`, fill it in, then run
`notebooks/01_extract_and_author.py` and `notebooks/02_ingest_and_index.py`.

### Databricks public-demo deployment

`databricks.yml` packages the project as a demo-only Asset Bundle. Its job
creates a schema and Volume inside an existing demo catalog, verifies three
staged eCFR files against the checksum-pinned manifest, authors the corpus,
merges governed chunk and relation rows, syncs Vector Search, and runs the
reviewed evaluation. Endpoint names are required deployment inputs; no
credential or workspace identifier is committed.

See `docs/databricks_demo_runbook.md` for validate, plan, deploy, run, evidence,
and teardown commands. Run `databricks bundle plan` before the first deployment;
local CI remains service-free even though the public demo has also completed in
an isolated live workspace.
Start with `dry_run=true` — it reports every action and writes nothing.

The core package has **no dependencies**. `requests` and
`databricks-vectorsearch` are needed only for the remote adapters.

---

## What this is not

- **Not a production retrieval engine.** `LocalVectorIndex` is TF-IDF: no
  embeddings, no ANN, no semantic generalisation. It exists so the layers above
  it — filtering, thresholds, expansion, budgeting, provenance — are fully
  exercised without a service.
- **Not a complete extractor set.** Markdown, delimited, and JSON are
  implemented. PDF, DOCX, XLSX, and PPTX are declared in
  `extraction.NOT_IMPLEMENTED` so the planner reports the gap instead of
  crashing on it.
- **Not redistributing raw public source files.** The repository includes a
  checksum-pinned acquisition manifest, official eCFR URLs, attribution, and a
  minimal structural fixture. Full raw XML is downloaded into ignored
  `data/raw/` so the demo stays reproducible without committing a data snapshot.
- **No OCR, no reranking, no incremental reference resolution.** Documented in
  [docs/roadmap.md](docs/roadmap.md) rather than implied.

---

## The stack

| | Its part here |
|---|---|
| ![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white) | The `structured_kb` package and CLI. The core pipeline runs on the standard library alone, which is why every test runs without a workspace. |
| ![Databricks](https://img.shields.io/badge/Databricks-Asset_Bundle_·_serverless_jobs-FF3621?style=flat-square&logo=databricks&logoColor=white) | The deployment target: `databricks.yml` packages the five-task public-demo job, run on serverless Free Edition. |
| ![Delta Lake](https://img.shields.io/badge/Delta_Lake-Unity_Catalog_tables-00ADD4?style=flat-square) | `knowledge_chunks` and `relation_edges` as managed tables, written with scope-safe snapshot merges inside a demo schema and Volume. |
| ![Vector Search](https://img.shields.io/badge/Vector_Search-delta_sync-1e2a32?style=flat-square&logo=databricks&logoColor=white) | The live index, synced from the chunk table and embedded with the `databricks-gte-large-en` serving endpoint, behind the `VectorIndex` protocol. |
| ![pytest](https://img.shields.io/badge/pytest-coverage-0A9EDC?style=flat-square&logo=pytest&logoColor=white) ![Ruff](https://img.shields.io/badge/Ruff-lint-D7FF64?style=flat-square&logo=ruff&logoColor=black) ![mypy](https://img.shields.io/badge/mypy-types-2a6db2?style=flat-square) | `scripts/validate.py`: lint, types, the test suite with an 82% coverage floor, package build and the local demo. |
| ![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-CI-2088FF?style=flat-square&logo=githubactions&logoColor=white) | Runs `scripts/validate.py` on Python 3.10 and 3.12 on every push, and scans the history for secrets with gitleaks. |
| ![Pillow](https://img.shields.io/badge/Pillow-evidence_panels-1e2a32?style=flat-square) | `scripts/render_portfolio_evidence.py` draws the live-evidence panels from reviewed CLI output, with identifiers left out. |

The "How it works" diagram is drawn by [`docs/brand/build.py`](docs/brand/build.py)
from the gold set and the pinned manifest; every word in it is set in code.

---

## Documentation

| | |
|---|---|
| [architecture.md](docs/architecture.md) | Stage-by-stage flow and why the boundaries fall where they do |
| [data-contracts.md](docs/data-contracts.md) | Every dataclass and table column, with provenance semantics |
| [retrieval.md](docs/retrieval.md) | Search, expansion, thresholds, budgets, context assembly |
| [evaluation.md](docs/evaluation.md) | The four metrics, current numbers, and the known miss |
| [roadmap.md](docs/roadmap.md) | What is deliberately absent, and what closing each gap needs |

Licensed MIT.
