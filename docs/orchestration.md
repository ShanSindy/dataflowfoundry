# Orchestration

Airflow runs the DAG `dff_pipeline`: `check_source -> ingest -> transform -> reconcile`. Validation,
normalisation and the staging load are one `ingest` task on purpose: they share a transaction, so a
delivery is never half loaded between tasks.

`transform` publishes the warehouse only if its data tests and reconciliation pass
([decision 0004](decisions/0004-audited-publication.md)). The `reconcile` task then checks what is
published.

| Behaviour | Setting |
|---|---|
| Schedule | daily; paused when first created; no catch-up |
| Overlap | one active run (`max_active_runs=1`), and commands also take database locks |
| Retries | 3, from 30 s with exponential backoff, only for temporary failures (exit 75 or killed) |
| Bad data | fails at once, no retry |
| Time limit | 30 minutes per task |
| Backfill | trigger with `{"through": "YYYY-MM-DD"}` to load only up to that delivery |
| Rebuild | trigger with `{"full_refresh": true}` |

Repeating a run is harmless: loaded deliveries are skipped, incremental models find nothing new.

## Start

```sh
docker compose --profile orchestration up -d --wait
```

Command-line steps and troubleshooting are in [operations.md](operations.md).

UI: http://127.0.0.1:8189, user `admin`, password in `secrets/airflow_admin_password`.
Airflow usage collection is disabled. CI runs the DAG once with `airflow dags test`, without the web server or
scheduler; the drills below were run locally.

## Failure drills (2026-12-10, standard profile, 150 deliveries)

| Drill | Observed |
|---|---|
| Delivery with a wrong checksum | `check_source` failed on its first try; later tasks did not run; no data changed |
| Ingest account refused the database, later restored | `ingest` failed three times, succeeded on the fourth; totals unchanged |
| `transform` process killed during a full refresh | task failed, retried and succeeded; totals unchanged |
| Manual trigger while a scheduled run was active | waited, then ran |

Reconciliation after the drills reported no differences.

## Limits
Airflow's own logs and metadata grow with each run; nothing prunes them automatically. One scheduler,
one machine. No alerting: a failed run is visible in the UI only.
