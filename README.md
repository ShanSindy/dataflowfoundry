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

## Business questions it answers

| Dashboard | Metrics |
|---|---|
| Executive overview | Net sales, net revenue, orders, average order value, data freshness |
| Product performance | Top products, units by category, return rate |
| Inventory and warehouses | Stockout rate, inventory turnover, units on hand |
| Fulfillment and logistics | On-time fulfillment, fulfillment hours, shipment delay rate, overdue shipments |
| Data operations | Accepted and rejected rows, rejection rules, load and build history |

Each metric has one written [definition](docs/metrics.md), including what it does not show.

## Measured, not claimed

On the machine described in [performance.md](docs/performance.md): 1.08 million source rows ingested
in 29 s, and a checked incremental warehouse build (data tests and row-by-row reconciliation before publication) in 11 s. The limits are written
down too: see [known limitations](docs/limitations.md). This is a portfolio project, not a production
system, and no person other than its author has reviewed it.

## Quick start

```sh
python scripts/init_secrets.py
docker compose --profile orchestration --profile bi up -d --build --wait
docker compose run --rm pipeline generate --profile standard --seed 42 --defects --out /data/inbox
```

Turn on `dff_pipeline` in Airflow (http://127.0.0.1:8189), then open Superset
(http://127.0.0.1:8188). Details, including logins: [operations.md](docs/operations.md).

Quality gates: `docker compose run --rm dev sh scripts/verify.sh`. End-to-end smoke test, with the
stack stopped: `python scripts/smoke.py`

## Security

One database role per job, a read-only BI login, containers without privileges, and only a small
gateway publishing ports, on loopback. These are checked by tests and against the running stack. It
has no TLS, secrets are local files, and upstream images still carry known advisories: see the
[security assessment](docs/security.md).

## Documentation

| Topic | Pages |
|---|---|
| Design | [Architecture and lineage](docs/architecture.md), [decisions](docs/decisions/), [threat model](docs/threat-model.md) |
| Data | [Synthetic data](docs/synthetic-data.md), [data dictionary](docs/data-dictionary.md), [quality rules](docs/data-quality.md), [warehouse model](docs/warehouse.md), [metrics](docs/metrics.md) |
| Running | [Operations](docs/operations.md), [orchestration](docs/orchestration.md), [dashboards](docs/dashboards.md), [recovery](docs/recovery.md) |
| Assessment | [Security](docs/security.md), [performance](docs/performance.md), [integrated verification](docs/verification.md), [limitations](docs/limitations.md) |
| Project | [Demonstration](docs/demo.md), [handoff](docs/handoff.md), [roadmap](docs/roadmap.md), [conventions](docs/conventions.md), [interview notes](docs/interview-notes.md) |
