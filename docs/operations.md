# Operations

Commands run from the repository root. In Git Bash on Windows, set `MSYS_NO_PATHCONV=1` first so
container paths such as `/data/inbox` are not rewritten.

## First time

Needs Docker with Compose, and Python 3 on the host. Allow about 10 GB of disk for images.

```sh
python scripts/init_secrets.py
docker compose --profile orchestration --profile bi build
docker compose --profile orchestration --profile bi up -d --wait
docker compose run --rm pipeline generate --profile standard --seed 42 --defects --out /data/inbox
```

Then open Airflow (http://127.0.0.1:8189) and turn on `dff_pipeline`. When its run finishes, open
Superset (http://127.0.0.1:8188). Both use the user `admin`; passwords are in
`secrets/airflow_admin_password` and `secrets/superset_admin_password`.

## Everyday

| Task | Command |
|---|---|
| Start | `docker compose --profile orchestration --profile bi up -d --wait` |
| Status | `docker compose --profile orchestration --profile bi ps` |
| Check isolation, hardening and secrets | `python scripts/check_deployment.py` |
| Logs | `docker compose logs --tail 100 airflow-scheduler` (or `superset`, `db`, `gateway`) |
| Stop, keeping data | `docker compose --profile orchestration --profile bi --profile test down` |
| Delete all project data | the same with `-v`. This cannot be undone; back up first |
| Quality gates | `docker compose run --rm dev sh scripts/verify.sh` |
| Back up or restore | [recovery.md](recovery.md) |

Services are not restarted automatically, neither after a crash nor when Docker starts, so starting
Docker for another project does not start these. After a crash or a reboot, run the start command
above again. Set `DFF_RESTART=unless-stopped` to have them restart by themselves. `on-failure` is not
a middle way: Docker also resumes, at its own start, every such container that exited with an error,
including ones you stopped, while the database stays down.

Containers created by an earlier release keep the old `unless-stopped` policy until recreated, which
the start command does (the data volumes are kept). To stop them coming back without recreating them,
find the project's folder with `docker compose ls -a` and either run
`docker compose --profile orchestration --profile bi stop` there (with that policy, stopped
containers stay stopped) or `docker update --restart no <names>`, with the names from
`docker ps -a`. Name the profiles: `superset`, `gateway` and the Airflow services belong to them, and
a command without them can leave those out.

### Pipeline steps without Airflow

```sh
docker compose run --rm pipeline check-source --inbox /data/inbox
docker compose run --rm pipeline ingest --inbox /data/inbox --data /data/lake
docker compose run --rm pipeline transform --data /data/lake
docker compose run --rm pipeline reconcile --data /data/lake
```

Use `/data/lake` as the data root, as the DAG does.

## Troubleshooting

| Symptom | Cause and action |
|---|---|
| `port is already allocated` | Something else uses 8188 or 8189. Stop it, or change the gateway ports in `compose.yaml` |
| `generate` refuses the folder | It writes only into a new or empty inbox |
| Logins fail after secrets were recreated | The database volume still has the old passwords. Restore the old secrets, or delete the volume and reload |
| A DAG run stays queued | The DAG is paused, or another run is active |
| `reconcile` reports every source total as 0 | Wrong `--data` root |
| Superset does not start | `docker compose --profile bi logs warehouse-init superset-init` |
| Dashboards show no data | The pipeline has not run yet. Generate deliveries and run the DAG |
| Containers cannot read secrets on Linux | Files must be readable by the container users (CI uses mode 644) |

## Updating images and dependencies

Images are pinned by digest and Python packages by hash. To update, follow
[security.md](security.md#keeping-images-current). Regenerate a lock with `pip-compile
--generate-hashes` using the Python version of the image that installs it.

## Growth

Staging keeps every delivered version. Airflow logs and metadata and Docker's build cache grow with
use and nothing prunes them. Watch `docker system df`.
