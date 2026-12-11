# Security assessment

Scope: a single-machine demonstration with synthetic data, bound to loopback. This is a
self-assessment by the project's own author and tooling. It is not an independent review, and the
project makes no claim of regulatory compliance or production readiness.

## Controls and how each is checked

| Control | Checked by |
|---|---|
| One database role per job; no application role is superuser or can create roles or databases | `tests/integration/test_roles.py` |
| BI login is read only, limited to 20 connections, 60 s statements and 1 GB of temporary files | `tests/integration/test_roles.py` |
| Each service login can open only its own database, not `postgres` or another tool's | `tests/integration/test_roles.py` |
| Delivery names, file names and symlinks cannot escape the inbox | `tests/unit/test_rawstore.py` |
| Hostile JSON (deep nesting, huge integers, `Infinity`), oversized manifests and lines are refused | `tests/unit/test_rawstore.py`, `tests/unit/test_validation.py` |
| File content reaches SQL only as parameters or `COPY` data | ingestion tests |
| Secrets stay out of Git | `scripts/check_secrets.py` in CI |
| Hash-locked Python dependencies | CI installs with `--require-hashes` and runs `pip-audit` |
| Containers: non-root, no effective capabilities, no privilege gain, memory, CPU and process limits | `scripts/check_deployment.py` |
| Only the gateway publishes ports, on 127.0.0.1; it holds no secrets and is not on the database network | `scripts/check_deployment.py` |
| Database, orchestration and BI containers have no route to the internet | `scripts/check_deployment.py` |
| Web APIs refuse anonymous requests and wrong passwords | `scripts/check_deployment.py` |
| No secret value appears in container environment settings, command lines or logs | `scripts/check_deployment.py` |

`check_deployment.py` runs on the host against the started stack. CI does not start Airflow or
Superset, so run it after changing `compose.yaml` or an image.

### Why there is a gateway

Setting `enable_ip_masquerade=false` on a bridge network did not block outbound connections on
Docker Desktop, so it is not used. The web applications are attached only to internal networks, and
a small TCP forwarder (`dataflowfoundry/forward.py`) carries the two published ports. The gateway
itself does have a route out.

## Image vulnerabilities

Scanned with Grype 0.122.1 (database of 2026-12-10) on exported image archives; the scanner was not
given the Docker socket. Counts are advisory matches, not distinct packages.

| Image | Fixable critical | Fixable high | All critical | All high |
|---|---|---|---|---|
| db | 0 | 0 | 1 | 86 |
| pipeline | 0 | 0 | 0 | 57 |
| airflow | 0 | 1 | 18 | 265 |
| superset | 14 | 97 | 35 | 214 |

What was done: Debian security upgrades at build time in all four images; the slim Airflow image
instead of the full one; patch releases of seven libraries in the Superset image; `uv` removed from
the Superset image after it has installed them.

What remains, and is accepted for a loopback demonstration:

- **Superset 6.1.0 is the latest release** and its image carries Python 3.10.21 and libraries whose
  fixes need a major version or a newer Python: `pillow`, `pyarrow`, `pyopenssl`, `cryptography`,
  `jaraco.context`, `wheel`, `dnspython`, `pyasn1`; Superset itself pins `msgpack` below the fixed
  release.
- **Airflow:** `dnspython`. The scanner also reports 45 old Debian package records from
  `/var/lib/dpkg/status.d` in the upstream hardened base; the live package database shows the
  upgraded versions. Nothing was deleted to hide them.
- **Unfixed advisories** in Debian packages have no release to move to.

Reaching these requires a login to a service that listens only on this machine, and the containers
holding them cannot connect out. That lowers the exposure; it does not remove the flaws. Do not
publish these services on a network.

## Residual risks

- No TLS. Passwords and session cookies cross the loopback interface in clear text.
- Anyone who can use Docker on this machine can read the secrets and the data.
- Secrets are plain files in `secrets/`; there is no rotation and no encryption at rest.
- Airflow's tasks run in the scheduler container, which therefore holds the pipeline's database
  passwords. A malicious DAG file would have them.
- SQL Lab in Superset lets a signed-in user query anything `dff_bi` may read.
- Applying OS upgrades at build time means two builds on different days can differ.
- No rate limiting or lockout on the web logins beyond what the tools provide.

## Keeping images current

1. Pull the newer tag, read its release notes, and replace the digest in the Dockerfile.
2. `docker compose --profile bi --profile orchestration --profile test build --no-cache --pull`
3. Run the gates, start the stack, run `python scripts/check_deployment.py`, and rescan.
