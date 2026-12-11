# DataFlowFoundry

From raw data to reliable business intelligence.

A single-machine batch data platform for a fictional multi-region retailer: deterministic synthetic
sources, idempotent ingestion, data quality with quarantine, a dimensional warehouse, orchestration
and dashboards. All data is synthetic.

**Status: in development.** [docs/roadmap.md](docs/roadmap.md) states what exists and what does not.

## Develop

Needs Docker Desktop (or Docker Engine with Compose) and Python 3 on the host to create secrets.

```sh
python scripts/init_secrets.py                        # once; files in secrets/ are git-ignored
docker compose run --rm dev sh scripts/verify.sh      # every quality gate
```

## Documentation

- [Architecture](docs/architecture.md)
- [Decisions](docs/decisions/)
- [Conventions, data provenance and secrets](docs/conventions.md)
- [Threat model](docs/threat-model.md) and [security assessment](docs/security.md)
- [Roadmap](docs/roadmap.md)
- [Synthetic data](docs/synthetic-data.md) and [data dictionary](docs/data-dictionary.md)
- [Data quality rules](docs/data-quality.md)
- [Warehouse model](docs/warehouse.md) and [metric definitions](docs/metrics.md)
- [Orchestration](docs/orchestration.md)
- [Dashboards](docs/dashboards.md)
- [Performance](docs/performance.md)
- [Recovery, backup and restore](docs/recovery.md)

## AI-assisted engineering

This project is built with AI assistance under the maintainer's direction. ChatGPT helped shape the
assignment and requirements; Claude Code designed, implemented, tested and documented the code and
reviewed its own work. No independent code review or human verification has taken place unless a
document says so.
