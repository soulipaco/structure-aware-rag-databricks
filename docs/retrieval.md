# Retrieval

Two mechanisms doing different jobs, plus a degradation path.

```mermaid
flowchart TD
    Q[Query + scope] --> F{Index available?}
    F -->|yes| V[Semantic search<br/>filters applied at the index]
    F -->|no| K[Keyword fallback<br/>over table rows]
    V --> TH[Resolve threshold<br/>from the backend]
    K --> TH
    TH --> C{Any candidate<br/>above it?}
    C -->|no| MISS[status = not_found<br/>+ machine-readable reason]
    C -->|yes| B[Budget selection<br/>in rank order]
    B --> X[Hierarchical expansion<br/>parent, then siblings]
    X --> A[Context assembly<br/>cited + provenance-labelled]
```

---

## Scope is an index filter, not a post-filter

```python
RetrievalScope(project_id="p1", collection_id="c1").as_filters()
# {"project_id": "p1", "collection_id": "c1", "indexable": True}
```

Applied as filters means a chunk outside the scope is never scored, never ranked,
and cannot leak through a paging bug. Cross-collection leakage becomes
structurally impossible rather than something a reviewer has to verify.

`indexable: True` is redundant with the index sync, which already excludes those
rows. It is stated anyway: a stale index that still contains metadata chunks must
not be able to serve them.

One index per collection, not one shared index, for the same reason — plus
deletion becomes dropping an index rather than a filtered delete.

---

## Semantic search finds candidates

The primary path. Given a question, it returns chunks whose embedded text is
semantically close. Good at "which part of the corpus is about this", and
indifferent to document structure.

The embedded column is `retrieval_text` — the breadcrumb-prefixed text — which is
what makes an otherwise context-free sentence findable.

**An empty result from a live index is a real answer.** The retriever does *not*
fall back to keyword matching in that case; doing so would manufacture weak hits
for a query the corpus genuinely does not cover, which is precisely the behaviour
that makes a system unable to say "I don't know".

---

## The threshold comes from the backend

Score scales are not comparable:

| Backend | Score | A good match |
|---|---|---|
| Embedding cosine | normalised dot product | ~0.75-0.9 |
| TF-IDF cosine (local) | sparse cosine on a short query | ~0.2-0.7 |
| Keyword fallback | share of query terms present | 0.34-1.0 |

A threshold hard-coded in the retrieval layer is therefore wrong for every backend
but the one it was tuned against — silently returning noise on one and nothing at
all on another. Each backend declares `default_threshold` and retrieval asks.

Precedence: explicit argument → configured `KB_SIMILARITY_THRESHOLD` → backend
default. Resolved **after** the path is known, because the keyword path scores on
a different scale than the index it replaced.

`LocalVectorIndex.DEFAULT_THRESHOLD = 0.15` is calibrated against the synthetic
corpus: in-scope queries score 0.19-0.67 and out-of-scope queries top out around
0.14, so it sits in the gap. `RetrievalResult.threshold` records what was actually
applied, and `low_confidence` is relative to it rather than to a fixed number.

---

## Hierarchical expansion repairs context

A semantic hit is a leaf, and a leaf often lacks the qualifier that makes it
correct. This is the concrete case, from the demo:

The query is *"does time waiting on the requester count toward the response
target"*. The best hit, at 0.67:

> **Response Targets > Exceptions to Response Targets**
> Targets are suspended while a request is waiting on information from the
> requester. Time spent in the waiting state does not count toward the 8 business
> hour target.

Correct chunk. But the 8-hour target it qualifies is defined in the *parent*
section, which the search did not return. Expansion walks the `SectionTree` —
rebuilt from breadcrumbs, no re-parse — and attaches it:

> **surrounding context** (for interpretation; cite the source above, not this):
> `[Response Targets]` Standard requests receive a first response within 8
> business hours. The clock starts when the request is acknowledged in the queue,
> not when it is submitted.

Order is parent first, then siblings — nearest useful context first.

Three constraints:

- **Never crosses a document boundary.** Documents commonly share heading paths
  ("Overview", "Scope"), so expansion is filtered on `document_id`.
- **Capped at 35% of the token budget.** Primary hits must keep the majority;
  expansion adds context, it does not replace the answer.
- **Never creates a citation.** The attached text is context for reading the hit.
  Presenting it as a separate source would imply the search found it.

Disable with `expand=False` or `KB_EXPAND_HIERARCHY=false`.

---

## The keyword path is a degradation path

Not a hybrid ranker. It exists for when no index is configured or the package is
missing, and it scores by the share of query terms present — deliberately on a
0-1 scale so the caller's threshold keeps its meaning across both paths.

`RetrievalResult.retrieval_path` records which path served the query, so a
dashboard can show how often the system is running degraded. A silent fallback
would make a package-installation problem look like a retrieval-quality problem.

---

## Budgets

Retrieval that returns 12k tokens has not answered anything; it has moved the
problem into the model's context window.

Chunks are taken **in rank order** until the budget is spent, then it stops. It
does not skip ahead to smaller chunks — reordering by size would quietly promote
a weak short chunk over a strong long one and make relevance a function of
length. The top hit is always returned even if it alone exceeds the budget, since
an empty result would misreport "nothing found" for a query that did match.

`RetrievalLog.dropped_by_budget` counts candidates that cleared the threshold but
did not fit. Persistently non-zero means the *budget* is the limiting factor, not
retrieval quality — a different fix from tuning the threshold.

---

## Context assembly

Where the provenance model pays off. Each source is rendered with its derivation,
groundedness, and an explicit quotability verdict:

```
Source 1:
  document: procedures/escalation_handling.md
  section: escalation_handling.md > Response Targets > Exceptions to Response Targets
  chunk_id: f1e73c93cebd4dfd035101454fe7dcc4
  similarity: 0.67
  derivation: observed
  groundedness: grounded
  quotable: yes
  content:
    ...
```

A downstream model is told, in the prompt, which text it may attribute to the
corpus and which it may only use to orient itself.

A miss renders an explicit reason and a standing instruction:

```
Status: no_relevant_context_found
Reason: no_chunks_above_similarity_threshold
Do not answer from prior knowledge. State that the knowledge base does not cover this.
```

Silence would read as "nothing relevant exists", which invites the model to
answer from its own priors. A stated reason does not.

A weak-but-passing result is flagged rather than presented as equal:

```
Caution: best match scored 0.18, below the confidence threshold.
Treat as weak evidence.
```

---

## Not implemented

Documented in [roadmap.md](roadmap.md), not implied here: reranking, query
expansion, and multi-hop retrieval across resolved reference edges. The reference
graph is built and available (`relations.graph()`); traversing it at query time is
not wired in.
