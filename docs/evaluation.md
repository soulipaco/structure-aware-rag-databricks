# Evaluation

Four metrics, each tied to a distinct failure. A single accuracy number hides all
four.

```bash
python pipelines/run_local_demo.py    # prints the evaluation section
```

---

## The metrics

| Metric | Question | A low value means |
|---|---|---|
| `hit_rate` | Did the right document appear at all? | Chunking or indexing problem |
| `mrr` | How highly was it ranked? | Ranking problem — the answer is there but the budget cuts it off |
| `evidence_rate` | Did the expected text appear in retrieved evidence? | The right document was found but the wrong part of it |
| `abstention_rate` | On uncovered queries, did it return nothing? | **The dangerous one** — the system cannot say "I don't know" |

Two of these need justifying.

**`evidence_rate` exists because `hit_rate` lies.** A hit on the right document
whose retrieved chunk does not contain the answer is still a miss, and hit rate
scores it as success. Measuring the text separately catches chunk boundaries that
split an answer away from its question.

Expanded context counts toward it. That is deliberate: expanded text is shown to
the model, and the entire point of hierarchical expansion is that the answer is
sometimes in the parent.

**`abstention_rate` exists because optimising recall produces a liar.** Push
recall alone and you get a system that always retrieves something — which scores
well on the first three metrics and confidently hands irrelevant context to every
out-of-scope question. The evaluation set therefore contains queries the corpus
genuinely does not answer, and returning nothing for them is the correct result.

`quotable_share` is reported too — the fraction of retrieved chunks whose text may
be quoted rather than paraphrased. It is not a quality score: a low value means
enrichment rewrote most chunks, so answers must paraphrase. It is reported so a
reader knows which mode the system is in.

---

## Current results

On the synthetic corpus, with the local TF-IDF index and no model:

```
Evaluated 6 in-scope and 2 out-of-scope query/queries

  hit rate         100.0%   right document retrieved
  MRR               1.000   rank of the right document
  evidence rate    100.0%   expected text present in evidence
  abstention rate  100.0%   correctly returned nothing
  quotable share   100.0%   chunks citable as source evidence
  mean context        239   tokens per answered query
```

`quotable_share` is 100% because the demo runs with `PassthroughClient`, which
generates nothing — so every chunk is source-observed. With a real model on the
same corpus, some chunks become `llm_generated` and this number drops. That is the
expected trade: more findable, less directly quotable.

---

## Interpreting the synthetic score

The current synthetic fixture scores 100% because its purpose is regression
coverage for pipeline contracts, scoping, evidence handling, and abstention. It
is small and deliberately constructed, so the score must not be presented as a
general retrieval benchmark.

`LocalVectorIndex` remains lexical and has no semantic generalisation. The live
public demonstration therefore reports its Databricks Vector Search results
separately, uses a backend-specific calibrated threshold, and retains the exact
question/evidence denominators.

---

## Adding a golden set

```python
GOLDEN_QUERIES = (
    {
        "query": "how long do standard requests have for a first response",
        "expect_document": "procedures/escalation_handling.md",
        "expect_text": "8 business hours",
    },
)

OUT_OF_SCOPE_QUERIES = (
    "what is the annual leave entitlement",
)
```

Then:

```python
from structured_kb.evaluation import evaluate

report = evaluate(
    retriever,
    RetrievalScope(project_id="p1", collection_id="c1"),
    golden=GOLDEN_QUERIES,
    out_of_scope=OUT_OF_SCOPE_QUERIES,
)
print(report.summary())
```

Three things make a golden set worth maintaining:

- **`expect_text` should be the value a reader would act on** — a threshold, an
  amount, a duration. Those are what a subtly wrong answer gets wrong.
- **At least one query should need two sections.** The demo's *"does time waiting
  on the requester count toward the response target"* is answerable only if the
  exception and its parent target are retrieved together. Without such a query,
  nothing tests hierarchical expansion.
- **Out-of-scope queries should be plausible, not absurd.** "What is the annual
  leave entitlement" is the kind of thing a user really asks a service-desk
  knowledge base. "What is the capital of France" tests nothing.

---

## What is not measured

Honest gaps, not oversights:

- **Answer quality.** This harness measures retrieval, not generation. Whether the
  downstream model uses retrieved context correctly needs a separate judged
  evaluation.
- **Enrichment quality.** `verify_grounding()` is checked by unit tests against
  known-good and known-bad cases, but there is no corpus-level measurement of how
  often a real model produces ungrounded output.
- **Latency and cost.** `duration_ms` is recorded per stage; nothing aggregates or
  regression-tests it.
- **Multi-hop retrieval.** The reference graph is built but not traversed at query
  time, so nothing measures it.

See [roadmap.md](roadmap.md).
