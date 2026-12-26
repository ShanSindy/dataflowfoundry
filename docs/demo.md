# Demonstration script

About ten minutes, from an existing checkout. Commands assume the images are built and
`secrets/` exists (see [operations.md](operations.md)).

| Step | Command or place | What to say |
|---|---|---|
| 1. Start | `docker compose --profile orchestration --profile bi up -d --wait` | One database, Airflow, Superset and a gateway; only the gateway publishes ports, on loopback. |
| 2. Make a source | `docker compose run --rm pipeline generate --profile standard --seed 42 --defects --out /data/inbox` (on an empty data volume) | About a million rows over 150 days, with known bad rows and late records. |
| 3. Load part of it | The three commands under [Load part of it](#load-part-of-it) | The same steps Airflow runs, held at 23 May so that a week is still to arrive. |
| 4. Show quality | Superset, http://127.0.0.1:8188, *Data operations* | Rejections by rule; each rejected line is in quarantine with its reason. |
| 5. Business view | *Executive overview*, then set the region filter | Values are recomputed from files by the reconciliation step, not only queried. |
| 6. Incremental load | Airflow, http://127.0.0.1:8189: turn on `dff_pipeline`, which starts a run | Four tasks: check source, ingest, build, reconcile. Only the new week loads; the freshness date moves. |
| 7. Run it again | Trigger `dff_pipeline` | Nothing changes: no duplicates, no new load attempts. |
| 8. Break something | The commands under [Break something](#break-something) | The load fails as temporary, waits, and succeeds on a later attempt. |
| 9. Recovery evidence | [recovery.md](recovery.md) | Interrupted load, full disk, concurrent runs, backup and restore. |

If asked about scale: [performance.md](performance.md) states what was measured and where it stops.

## Load part of it

```sh
docker compose run --rm pipeline ingest --inbox /data/inbox --data /data/lake --through 2026-05-23
docker compose run --rm pipeline transform --data /data/lake
docker compose run --rm pipeline reconcile --data /data/lake
```

## Break something

Take away the loader's right to connect, trigger `dff_pipeline` in Airflow, and wait for `ingest`
to show that it will retry. Then give the right back.

```sh
echo "REVOKE CONNECT ON DATABASE dff FROM dff_ingest" | docker compose exec -T db psql -U dff_admin -d dff
echo "GRANT CONNECT ON DATABASE dff TO dff_ingest" | docker compose exec -T db psql -U dff_admin -d dff
```
