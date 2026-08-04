# Databricks notebook source
# MAGIC %md
# MAGIC # 0 — Bootstrap the public eCFR demo
# MAGIC
# MAGIC Creates only the configured schema and Volume inside an **existing** demo
# MAGIC catalog. It does not create a catalog, endpoint, cluster, or credential.

# COMMAND ----------

dbutils.widgets.text("catalog", "portfolio_demo", "Existing demo catalog")
dbutils.widgets.text("schema", "structured_kb", "Demo schema")
dbutils.widgets.text("volume", "ecfr_demo", "Demo volume")

# COMMAND ----------

import re


def identifier(value: str, label: str) -> str:
    """Fail closed before interpolating a Unity Catalog identifier."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return f"`{value}`"


catalog = identifier(dbutils.widgets.get("catalog").strip(), "catalog")
schema = identifier(dbutils.widgets.get("schema").strip(), "schema")
volume = identifier(dbutils.widgets.get("volume").strip(), "volume")

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{schema}")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {catalog}.{schema}.{volume}")

volume_root = "/Volumes/{}/{}/{}".format(
    dbutils.widgets.get("catalog").strip(),
    dbutils.widgets.get("schema").strip(),
    dbutils.widgets.get("volume").strip(),
)
for directory in ("raw", "authored", "state"):
    dbutils.fs.mkdirs(f"{volume_root}/{directory}")

print(f"Public-demo storage ready: {volume_root}")
print("The next task downloads only manifest-pinned, checksum-verified eCFR XML.")
