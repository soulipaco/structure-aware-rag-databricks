# Databricks public-demo runbook

This runbook deploys only the public eCFR demonstration. The bundle uses
serverless job compute and assumes three existing workspace resources:

- a Unity Catalog catalog in which the caller may create a schema and Volume;
- a text-embedding Model Serving endpoint;
- a Vector Search endpoint.

It does not create or modify a catalog, endpoint, credential, production job, or
private-data location. The bootstrap task creates
`<catalog>.<schema>.<volume>` and the pipeline writes only the configured
`project_id` / `collection_id` scope.

## Preflight

Use Databricks CLI 0.280 or later and authenticate a demo workspace profile:

```powershell
databricks auth profiles
databricks current-user me --profile DEMO
```

Validate and inspect the deployment plan before creating resources:

```powershell
databricks bundle validate --target dev --profile DEMO `
  --var="embedding_endpoint=<embedding-endpoint>" `
  --var="vector_endpoint=<vector-search-endpoint>"

databricks bundle plan --target dev --profile DEMO `
  --var="embedding_endpoint=<embedding-endpoint>" `
  --var="vector_endpoint=<vector-search-endpoint>"
```

Override `catalog`, `schema`, or `volume` with additional `--var` arguments when
the defaults are not appropriate. Leave `llm_endpoint` blank for the fully
deterministic evidence-only demonstration.

## Deploy and run

```powershell
databricks bundle deploy --target dev --profile DEMO `
  --var="embedding_endpoint=<embedding-endpoint>" `
  --var="vector_endpoint=<vector-search-endpoint>"
```

If workspace serverless compute has no public egress, stage the three locally
acquired and checksum-verified XML files before running. The job re-verifies
every byte against the deployed manifest and fails before ingestion on any
mismatch:

```powershell
python scripts/acquire_ecfr_demo.py --check

databricks fs cp --recursive data/raw/ecfr `
  dbfs:/Volumes/<catalog>/<schema>/<volume>/raw `
  --overwrite --profile DEMO
```

Then run the deployed job:

```powershell

databricks bundle run ecfr_public_demo --target dev --profile DEMO `
  --var="embedding_endpoint=<embedding-endpoint>" `
  --var="vector_endpoint=<vector-search-endpoint>"
```

Expected governed outputs are `knowledge_chunks` and `relation_edges` in the
configured schema, plus raw/authored/state directories in the configured
Volume. The pinned corpus should produce 82 chunks, 47 resolved relation rows,
and 13 explicit out-of-corpus rows. Confirm actual counts from the job output;
do not treat these expectations as proof of a successful run.

The default live score floor is `0.66` for `databricks-gte-large-en`. It was
calibrated from the reviewed demo set after fixing score parsing: the weakest
in-scope top hit scored 0.6716 and the strongest out-of-scope top hit scored
0.6545. Recalibrate rather than reusing this value with another embedding model.

## Portfolio evidence

The fifth job task waits for the triggered Vector Search update and fails unless
the relationship-aware path passes all five reviewed questions, all ten citation
and evidence checks, and both abstention checks. Capture only:

1. the successful five-task job graph;
2. scoped table counts and relation-resolution status;
3. the evaluation output for the five reviewed questions.

Crop workspace URL, identity, cluster IDs, tokens, and unrelated catalog names.

## Teardown

First remove the bundle-managed job and synced workspace files:

```powershell
databricks bundle destroy --target dev --profile DEMO `
  --var="embedding_endpoint=<embedding-endpoint>" `
  --var="vector_endpoint=<vector-search-endpoint>"
```

Bundle destroy deliberately does not delete the schema, tables, or Volume
because they contain run evidence and are not bundle-managed resources. After
reviewing the exact target, remove the demo schema separately in the Databricks
SQL editor if desired. Do not use `CASCADE` until you have confirmed the fully
qualified demo schema contains nothing else.
