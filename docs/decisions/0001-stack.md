# 0001. Technology stack

Date: 2026-12-10. Status: accepted.

## Context
One Windows desktop, no spending, batch data of up to about a few million rows. The host has only
Python 3.14, which not every data tool supports.

## Decision
| Concern | Choice |
|---|---|
| Runtime | Python 3.12 in containers, dependencies locked with hashes |
| Validation | Plain Python with a declared contract per file |
| Columnar files | Apache Parquet through PyArrow |
| Warehouse | PostgreSQL 18 |
| Transformation | dbt Core with dbt-postgres |
| Orchestration | Apache Airflow 3 (own image; the pipeline runs in a separate virtualenv) |
| BI | Apache Superset |
| Money | Integer minor units (cents); never floating point |

## Reasons and rejected options
- **Pandas**: floats and silent type coercion work against exact money and per-row rejection reasons.
- **Polars, DuckDB**: faster, but nothing measured needs them yet. Revisit if validation is the
  bottleneck. DuckDB would also be a second SQL engine beside the warehouse.
- **Metabase**: simpler to run, but exporting dashboards as files is a paid feature; Superset can
  export and import them for free, which makes dashboards reproducible.
- **Spark, Kafka, Kubernetes**: no requirement for distribution or streaming.
- **A custom web app**: an established BI tool answers the questions with less code.

## Consequences
Superset and Airflow are the heaviest parts, so they run only when needed and have memory limits.
Row-by-row validation limits throughput; it must be measured before any claim.
