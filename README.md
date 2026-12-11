# DataFlowFoundry

From raw data to reliable business intelligence.

A single-machine batch data platform for a fictional multi-region retailer: deterministic synthetic
sources, idempotent ingestion, data quality with quarantine, a dimensional warehouse, orchestration
and dashboards. All data is synthetic. It runs locally in containers and costs nothing to run.

![Executive overview dashboard](docs/images/executive-overview.png)

## What it does

```mermaid
flowchart LR
  A[Delivery folders] --> B[Verify and keep raw] --> C[Validate, quarantine] --> D[(Staging)]
  D --> E[dbt dimensions, facts, marts] --> F[Reconcile against files] --> G[Superset]
```

| | |
|---|---|
| Idempotent loading | A delivery loads completely or not at all, once; corrections are new deliveries |
| Quality | Per-line rules with quarantine and reasons; failure classes per delivery |
| Warehouse | Six facts, a type 2 product dimension, data tests on every build |
| Trust | Totals recomputed from files by a second implementation and compared |
| Operations | Airflow retries only temporary failures; backup with verified restore; recovery drills |
| Isolation | A database role per job; web apps with no route out; checked on the running stack |

Stack: Python 3.12, PostgreSQL 18, dbt Core, Apache Airflow 3, Apache Superset, Docker Compose.

## Measured, not claimed

On the machine described in [performance.md](docs/performance.md): 1.08 million source rows ingested
in 29 s, a warehouse build with its tests in 6 s, and reconciliation in 1.3 s. The limits are written
down too: see [known limitations](docs/limitations.md). This is a portfolio project, not a production
system, and it has had no independent review.

## Quick start

```sh
python scripts/init_secrets.py
docker compose --profile orchestration --profile bi up -d --build --wait
docker compose run --rm pipeline generate --profile standard --seed 42 --defects --out /data/inbox
```

Turn on `dff_pipeline` in Airflow (http://127.0.0.1:8189), then open Superset
(http://127.0.0.1:8188). Details, including logins: [operations.md](docs/operations.md).

Quality gates: `docker compose run --rm dev sh scripts/verify.sh`

## Documentation

| Topic | Pages |
|---|---|
| Design | [Architecture and lineage](docs/architecture.md), [decisions](docs/decisions/), [threat model](docs/threat-model.md) |
| Data | [Synthetic data](docs/synthetic-data.md), [data dictionary](docs/data-dictionary.md), [quality rules](docs/data-quality.md), [warehouse model](docs/warehouse.md), [metrics](docs/metrics.md) |
| Running | [Operations](docs/operations.md), [orchestration](docs/orchestration.md), [dashboards](docs/dashboards.md), [recovery](docs/recovery.md) |
| Assessment | [Security](docs/security.md), [performance](docs/performance.md), [integrated verification](docs/verification.md), [limitations](docs/limitations.md) |
| Project | [Demonstration](docs/demo.md), [handoff](docs/handoff.md), [roadmap](docs/roadmap.md), [conventions](docs/conventions.md), [interview notes](docs/interview-notes.md) |

## AI-assisted engineering

This project is built with AI assistance under the maintainer's direction. ChatGPT helped shape the
assignment and requirements; Claude Code designed, implemented, tested and documented the code and
reviewed its own work. No independent code review or human verification has taken place unless a
document says so.
