# Architecture

Ten stages, split across two halves that meet at one file format.

```mermaid
flowchart TD
    U[Upstream source] -->|connector| LZ[(Governed landing zone)]

    subgraph AUTH["Authoring half — reads files, knows nothing about indexes"]
        LZ --> D[1. discover]
        D --> P[2. plan]
        P --> E[3. extract]
        E --> Q[4. validate]
        E --> R[5. detect references]
        R --> RR[6. resolve references]
        Q --> A[7. author]
        RR --> A
    end

    A --> KB[(Authored documents<br/>front matter + body)]

    subgraph INGEST["Ingest half — reads authored documents, knows nothing about formats"]
        KB --> C[8. chunk]
        C --> N[9. enrich]
        N --> T[(10. knowledge_chunks table)]
        T -->|delta sync| IX[(Vector index)]
    end

    IX --> S[Semantic search]
    T --> X[Hierarchical expansion]
    S --> CA[Context assembly]
    X --> CA
    CA --> M[Downstream model]

    T -.-> OBS[(Telemetry)]
    S -.-> OBS
```

The seam matters. Everything left of the authored documents is about reading
files; everything right of it consumes one format and never learns what a `.docx`
is. Adding a file type touches one half. Changing the chunker touches the other.

---

## The landing zone

Documents are staged into a governed location before anything reads them. Not for
convenience — for three properties that are hard to retrofit:

**Stable identity.** `source_id` is derived from the path *inside* the landing
zone, never from content or from an upstream system's internal id. An edited
document keeps its identity, so the pipeline can distinguish "this changed" from
"this is new". Ids derived from an upstream identifier break the moment that
system is reorganised.

**Auditable point-in-time state.** The manifest records the content hash and
modification time actually processed. Without it, "why does the index say that?"
has no answer, because the upstream document has since changed.

**One access boundary.** The pipeline needs read access to a single location
rather than credentials for every source system.

Transfer *into* the zone is deliberately out of scope for the pipeline. A
connector's whole job is to put files there and report what it put
([`sources.py`](../src/structured_kb/sources.py)). `LocalDirectorySource` is
implemented; `ManualUploadSource` models the common governed case where an
operator or scheduled export drops files in, so that path stays visible in the
run log instead of being an undocumented precondition.

---

## Stages 1-2: discover and plan

Discovery walks the zone, classifies each file **by location**, and hashes it.
Classification is by folder rather than content sniffing because the folder a
document is filed under is a deliberate human statement about what it is, and it
stays stable while content is edited.

Planning turns the manifest into one explicit decision per file.

**Files are not interchangeable.** A spreadsheet of scoring criteria needs sheet
iteration and table fidelity; a slide deck needs speaker notes; a scanned PDF
needs OCR. Get it wrong and the failure is silent — you still get text, just
without the structure that carried the meaning. `ExtractionCapabilities` resolves
six requirements from `(category, file_type)` up front, so the decision is
reviewable before compute is spent, and an extractor that cannot meet one records
a warning on the result rather than quietly producing less.

**Skips are decisions.** A file is skipped when its content hash *and* extractor
version both match the prior run — a version bump invalidates prior output
because the same input now produces different output. Every skip carries a
reason, because "873 skipped" is either a healthy incremental run or an incident
and the number alone cannot tell you which.

---

## Stages 3-4: extract and validate

Every extractor returns one `ExtractionResult`, so everything downstream is
written once. Three are implemented (markdown, delimited, JSON); PDF, DOCX, XLSX
and PPTX are listed in `extraction.NOT_IMPLEMENTED` so the planner reports the
gap up front instead of crashing mid-run.

`Section` carries `level`, `heading_path`, and `parent_section_id`. The
breadcrumb is the load-bearing field — it is what later stages use to give a
context-free chunk its meaning and to rebuild the section tree.

Validation is deterministic and runs **before** any model spend. The
`issues` / `warnings` split is the useful part: an issue means the extraction
probably did not work and the document should not be trusted; a warning means it
worked but someone should look. Only issues can fail a document, so noisy
warnings never block a run. The checks target failure modes that produce
plausible-looking output: a 40-char "extraction", a document whose sections are
mostly empty, one 20k-char section with no headings (nothing for the chunker to
work with, so retrieval will return whole documents).

---

## Stages 5-6: references

Enterprise documents point at each other constantly, and flat retrieval loses
every one of those edges — so an answer depending on two documents can only ever
be half right.

Recovering them is two passes, deliberately:

- **Detection** is per-document, cheap, and tuned for recall. It looks for a cue
  phrase followed by a title-cased run, plus explicit file mentions.
- **Resolution** needs the whole corpus to map a string onto a document id, and
  it is where precision is won.

Resolution is **conservative**: a candidate matching zero or several documents
stays unresolved. A wrong edge sends context assembly to an unrelated document
with full confidence, which is worse than a missing one.

For the public CFR corpus, explicit section-symbol citations also become typed
`relation_edges` rows. Resolution is exact and scope-bound. At retrieval time a
bounded one-hop expansion adds referenced chunks as separate citations; it does
not disguise them as parent context or infer an edge from semantic similarity.

---

## Stage 7: authoring

The boundary. Extraction artifacts become documents with **provenance in
structured front matter and only answerable content in the body**.

This is not a formatting preference. Body prose becomes retrievable chunks. An
authoring format that writes metadata as `## Source` and `## Extraction Notes`
sections puts a near-identical block into every document in the corpus, and those
blocks then compete with real content for every query — short, topically generic,
and as numerous as the corpus itself. A query about a policy retrieves forty
"Source" sections.

The provenance block has four evidence-conditioned groups. Each is populated only
when the extraction produced a basis for it, and each has an explicit
"nothing found" form so absence of evidence is distinguishable from absence of
processing:

| Group | Fields | Empty form |
|---|---|---|
| scope | `category`, `account_id`, `form_id` | `""` when the source identifies none |
| source | `source_file`, `source_location` | always present — the citation anchor |
| references | `references`, `unresolved_references` | `[]` when the detector found none |
| extraction notes | `extraction_method`, `ocr_used`, `confidence`, `warnings` | `warnings: []` when checks passed |

`DocumentProvenance.evidence_flags()` reports which groups actually found
something.

---

## Stage 8: chunking

Boundaries follow the document's own headings, so a chunk is a unit the author
intended. Every chunk records the full breadcrumb, which is later prepended to
the embedded text — that is what makes "Must be at least B2" findable as
`Language Requirements > Written Assessment > Must be at least B2`.

Sections over target split on paragraph boundaries with one paragraph of overlap,
so a rule spanning a boundary stays retrievable from either side. An H1 is
treated as the document title, not a section, so it never prefixes every
breadcrumb in the corpus with the same non-discriminating string.

Metadata sections are marked `indexable = False` rather than dropped — the row
survives for audit, but never reaches the index. Non-indexability is inherited:
a subsection under a meta heading is metadata too.

`SectionTree` reconstructs the navigable document from breadcrumbs alone, with no
second parse. It is what makes stage-8 output sufficient for hierarchical
expansion at query time.

---

## Stage 9: enrichment

Where model-generated text enters, and therefore where the central rule is
enforced. Two text fields on every chunk:

- `retrieval_text` — embedded. May be generated; carries the breadcrumb. Its only
  job is matching a query.
- `evidence_text` — the document's own words. The only thing quotable.

When a model rewrites a passage, the rewrite becomes retrieval text and the
original stays as evidence.

**The gate is verified, not trusted.** `verify_grounding()` checks generated text
against its source independently, on two axes:

1. **Value preservation.** Every number, amount, percentage, duration, and
   identifier in the generated text must appear in the source. This catches the
   failure mode that matters most — fluent text with an altered threshold reads
   as authoritative and is wrong in the one place a reader will act on.
2. **Vocabulary overlap.** Enough meaningful words must come from the source,
   which catches wholesale invention.

The weaker of the model's claim and the measurement wins. Only
grounded/partial content is indexable.

Nothing aborts: an unavailable client, a failed call, a malformed response, or a
source chunk the model silently omitted all degrade to observed passthrough. A
model dropping a passage would otherwise be data loss no test could see.

---

## Stage 10: indexing

Chunks are merged into a Delta table on `chunk_id`; the index syncs **from the
table**.

The Databricks notebook treats one project/collection as a complete snapshot:
matching rows update, new rows insert, and stale rows delete only inside that
scope. The same contract writes `relation_edges` by `edge_id`. It never uses a
whole-table overwrite.

The table is authoritative, the index is a disposable projection. So rebuilding
an index never re-runs a model call, and lineage is a table query. Ids are
content-derived and stable, so a merge leaves unchanged rows alone — which is
what keeps an unchanged corpus from being fully re-embedded.

The embedded column is `retrieval_text` and it is **immutable once an index
exists**. An index built against a different column cannot be patched, only
recreated, and the symptom is not an error — it is plausible, quietly worse
results. `needs_recreate()` detects the mismatch and `write_and_sync()` warns.

---

## Retrieval

Covered in [retrieval.md](retrieval.md). In short: semantic search finds
candidates, hierarchical expansion repairs their context, scope filters are
applied at the index rather than after it, and everything is budgeted.

---

## Configuration

Every deployment-specific value comes from a `KB_*` environment variable with an
obviously-fake default (`REPLACE_WITH_...`). `Settings.validate()` catches
inconsistent combinations — `llm_enabled` with a placeholder endpoint — and
`validate(require_remote=True)` additionally checks what only matters when
talking to a workspace, so a local run is never blocked by an endpoint name it
will not use. Credentials are `repr=False` and masked by `redacted()`.

---

## Observability

Two record types for two questions.

`ProcessingLog` answers "what happened during this run, and where did it go
wrong?" — one record per stage event, scoped to a batch.

`RetrievalLog` answers "why did the system answer that?" — one record per query,
holding **candidates as well as selections**. That distinction is the one that
earns its keep: a log recording only what was returned cannot separate a
retrieval miss from a selection problem, and those have opposite fixes.
`dropped_by_budget` surfaces it directly.

Records carry ids, scores, and counts — never document text — so telemetry can be
retained and analysed without becoming a second copy of the corpus under a weaker
access policy.
