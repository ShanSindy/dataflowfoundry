# Initial threat model

Scope: a local demonstration on one machine with synthetic data. Not designed for a network.

| Threat | Control | Verified by |
|---|---|---|
| Remote access to services | Published ports bind to 127.0.0.1; database has no published port | deployment checks |
| Excess database privilege | One role per responsibility; BI is read only | `tests/integration/test_roles.py` |
| SQL injection from file content | Parameterised statements and COPY; identifiers come from code | ingestion tests |
| Path traversal through delivery names | Names are validated against a strict pattern | ingestion tests |
| Oversized or malformed input | Size and row limits; per-row rejection | ingestion tests |
| Secrets in Git or logs | Ignored folder, secret scan, no secret in repr | CI, unit tests |
| Vulnerable dependencies | Hash-locked versions and pip-audit | CI |

"Verified by" entries for ingestion and deployment apply once those parts exist (see the roadmap).

Not addressed: TLS, multi-user authentication beyond the tools' own, host compromise, a malicious
administrator, encryption at rest.
