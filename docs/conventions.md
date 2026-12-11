# Conventions, data provenance and secrets

## Engineering
- Test first for behaviour. Integration tests use the disposable `testdb` service, never demo data.
- Changes arrive by pull request with Conventional Commit titles and standard merge commits.
- Do not weaken a test or threshold to get a pass.

## Data
- Timestamps are UTC. Business dates are the UTC date unless a model says otherwise.
- Money is stored as integer cents with a currency code. The first release is USD only.
- Every rejected record keeps its delivery, file, line number and reason.

## Provenance
All data is produced by the generator in this repository from a seed. No real company, person,
address, payment card or health data may be added. Names are invented labels such as `Customer 0042`.

## Secrets
`scripts/init_secrets.py` writes random values to `secrets/` (git-ignored). Services receive them as
mounted files. They are never printed, logged, committed or passed as command arguments.
CI creates throwaway values on each run.
