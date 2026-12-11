# Threat model

Scope: a local demonstration on one machine with synthetic data. Not designed for a network.
Controls, how each is checked, scan results and residual risks are in [security.md](security.md).

| Threat | Control |
|---|---|
| Remote access to services | One gateway publishes two ports on 127.0.0.1; the database publishes none |
| A compromised web application sending data out | Database, orchestration and BI have no route to the internet |
| Excess database privilege | One role per job; BI is read only and resource limited |
| SQL injection from file content | Parameterised statements and COPY; identifiers come from code |
| Path traversal through delivery or file names | Strict name patterns, contract file list, symlinks refused |
| Oversized or hostile input | Size and line limits; parser failures become named rejections |
| Secrets in Git or logs | Ignored folder, secret scan, runtime log check |
| Vulnerable dependencies | Hash locks, pip-audit, image scanning |

Not addressed: TLS, multi-user authentication beyond the tools' own, host compromise, a malicious
administrator, encryption at rest.
