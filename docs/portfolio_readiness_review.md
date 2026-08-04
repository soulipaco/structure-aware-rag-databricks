# Portfolio readiness review

**Review date:** 2026-08-04

**Verdict:** ready for a public portfolio release with the documented scope and
limitations retained.

This document replaces the pre-remediation audit. Claims below reflect the
current repository and the completed Databricks Free Edition demonstration.

## What is now demonstrated

| Area | Current evidence |
|---|---|
| Public corpus | Checksum-pinned eCFR Title 21 Parts 11, 210, and 211 as of 2026-07-31, with official source and reuse metadata. |
| Structure | XML hierarchy is preserved through sections, heading paths, stable IDs, authored documents, and bounded context expansion. |
| Evidence boundary | Source-observed `evidence_text` remains separate from generated or normalized retrieval aids. |
| Relationship retrieval | Exact CFR citations are persisted as governed edges; only resolved, in-corpus targets are followed for one hop. |
| Governed persistence | Scope-safe Delta snapshot merges update the active project/collection and remove stale rows without overwriting unrelated data. |
| Databricks deployment | A five-task Asset Bundle completed successfully on serverless Databricks Free Edition. |
| Live data state | 82 managed chunk rows, 60 relationship rows (47 resolved and 13 out-of-corpus), and 82 indexed rows. |
| Live evaluation | Baseline: 2/5 questions and 7/10 citation/evidence recall. Exact-edge path: 5/5 and 10/10. Both abstained on 2/2 out-of-scope questions. |
| Reproducibility | Python 3.10 is the supported floor; development tools and the Databricks Vector Search client are version constrained. |
| Reviewer evidence | The README contains a successful job graph, governed-state panel, live comparison, and one-hop retrieval trace. |

## Publication strengths

1. The repository proves its central claim on a real, public, cross-referential
   corpus rather than relying only on synthetic fixtures.
2. The live workflow demonstrates storage bootstrap, pinned-input verification,
   extraction/authoring, governed ingestion, index synchronization, and reviewed
   retrieval evaluation as separate observable tasks.
3. The evaluation compares the same questions and denominators across both
   retrieval configurations and preserves the out-of-scope abstention check.
4. Public artifacts exclude workspace URLs, identities, resource IDs, tokens,
   storage locations, and private source material.
5. Local service-free tests exercise the architectural contracts independently
   of the live workspace.

## Scope that must remain explicit

- The reviewed public set is intentionally small: five in-scope questions and
  two out-of-scope questions. Results are demonstration evidence, not a
  production accuracy estimate.
- Relationship traversal is limited to one exact, resolved CFR edge. General
  multi-hop graph traversal, cycle handling, fusion, and reranking are not
  implemented.
- Retrieval quality is measured; downstream answer-generation faithfulness is
  not yet evaluated.
- PDF, DOCX, XLSX, PPTX, and OCR extraction remain roadmap items. The public
  demonstration exercises the implemented eCFR XML path.
- Logical `project_id`/`collection_id` filters are not a substitute for caller
  authorization and production Unity Catalog grant design.
- The local repository begins with a fresh reviewed history. There is no older
  Git history to audit, so the publication check covers the current tree and all
  future commits.

## Release checks

The release candidate must pass:

```bash
python scripts/validate.py
python pipelines/run_public_demo.py
python -m build
python -m pip check
```

In addition:

- verify ignored raw XML, local Databricks bundle state, environments, caches,
  build outputs, credentials, and notebook outputs are not tracked;
- scan the complete staged tree for credentials, workspace/user identifiers,
  private absolute paths, and unexpected large files;
- inspect Markdown links and every committed image;
- publish only after reviewing `git status` and the complete initial diff.

## Next improvements after publication

1. Expand the reviewed eCFR gold set across more factual, parent-context,
   multi-evidence, and insufficient-evidence cases.
2. Add answer-generation evaluation for citation correctness, unsupported
   claims, and evidence faithfulness.
3. Introduce a separately measured hierarchical candidate source and rank-based
   fusion before considering reranking.
4. Add a second public corpus with different document structure to test whether
   the architecture generalizes beyond CFR citations.
