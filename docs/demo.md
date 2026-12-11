# Demonstration script

About ten minutes, from an existing checkout. Commands assume the images are built and
`secrets/` exists (see [operations.md](operations.md)).

| Step | Command or place | What to say |
|---|---|---|
| 1. Start | `docker compose --profile orchestration --profile bi up -d --wait` | One database, Airflow, Superset and a gateway; only the gateway publishes ports, on loopback. |
| 2. Make a source | `docker compose run --rm pipeline generate --profile standard --seed 42 --defects --out /data/inbox` (on an empty data volume) | About a million rows over 150 days, with known bad rows and late records. |
| 3. Load part of it | Airflow, http://127.0.0.1:8189: trigger `dff_pipeline` with `through` = `2026-05-23` | Four tasks: check source, ingest, build, reconcile. |
| 4. Show quality | Superset, http://127.0.0.1:8188, *Data operations* | Rejections by rule; each rejected line is in quarantine with its reason. |
| 5. Business view | *Executive overview*, then set the region filter | Values are recomputed from files by the reconciliation step, not only queried. |
| 6. Incremental load | Trigger `dff_pipeline` again with no `through` | Only the new deliveries load; the freshness date moves. |
| 7. Run it again | Trigger once more | Nothing changes: no duplicates, no new run rows. |
| 8. Break something | `docker compose stop db`, trigger, then `docker compose start db` | The step fails as retryable and succeeds on a later attempt. |
| 9. Recovery evidence | [recovery.md](recovery.md) | Interrupted load, full disk, concurrent runs, backup and restore. |

If asked about scale: [performance.md](performance.md) states what was measured and where it stops.
