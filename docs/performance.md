# Performance

Measured on 2026-12-10 with `python scripts/benchmark.py --profile <name> --out results.json`,
which builds an empty stack, runs each stage and removes the stack. Each figure is a single run, so
treat differences of a few percent as noise.

**Machine:** Intel Core Ultra 7 265KF, Windows 11, Docker Desktop 29.10.1 (20 CPUs and 15.4 GB
available to it). Each container is limited to 2 CPUs and 2 GB. PostgreSQL 18.7 with its default
`shared_buffers` of 128 MB. Times are taken inside the container and exclude container start-up.

## Data

| Profile | Deliveries | Source rows | Rejected (injected defects) | Late | Database | Data volume |
|---|---|---|---|---|---|---|
| small | 60 | 103,930 | 479 | 254 | 41 MB | 21 MB |
| standard | 150 | 1,079,007 | 1,199 | 4,394 | 277 MB | 198 MB |
| extended | 365 | 3,861,833 | 3,076 | 17,829 | 931 MB | 710 MB |

## Stage times in seconds (peak memory of the pipeline process)

| Stage | small | standard | extended |
|---|---|---|---|
| Generate source files | 0.7 | 5.5 (194 MB) | 19.9 (478 MB) |
| Verify manifests and checksums | 0.4 | 0.5 | 0.5 |
| Parse and validate only | 0.4 | 3.5 (25 MB) | 11.9 (25 MB) |
| Ingest everything but the last day | 4.1 | 29.0 (124 MB) | 75.2 (145 MB) |
| First warehouse build and data tests | 3.9 | 5.8 | 16.2 |
| Ingest one more day | 0.9 | 1.6 | 3.2 |
| Incremental build | 4.1 | 6.3 | 16.5 |
| Full rebuild | 4.0 | 5.9 | 16.4 |
| Reconcile | 0.7 (175 MB) | 1.3 (337 MB) | 3.3 (685 MB) |

Ingestion runs at about 37,000 rows a second on the standard profile and 51,000 on the extended one.
Validation is about an eighth to a sixth of ingestion time; the rest is mostly database work
and writing files. The database container's memory peaked at 290 MB, 1.2 GB and 2 GB (its limit,
which includes file cache).

## Dashboard queries

Server execution time of all 32 chart aggregates, five runs each, as the BI role:

| Profile | Median | Slowest |
|---|---|---|
| small | 0.1 ms | 0.5 ms |
| standard | 0.3 ms | 1.9 ms |
| extended | 0.5 ms | 4.3 ms |

The marts are small summary tables, which is why. This does not include Superset's own work or the
browser.

## Repeated runs

Three more rounds of ingest and build with no new data left the database size, the data volume and
the run log unchanged on every profile.

## Findings

**Reconciliation memory, fixed.** It used to turn every record into a Python object: 19.5 s and
1,508 MB on the extended profile, heading for the 2 GB limit at around five million rows. Keeping the
data columnar and reading only the needed columns brought that to 3.3 s and 685 MB.

**Incremental builds are not faster than full rebuilds.** The incremental facts rewrite only changed
rows, but the staging views work out the current version of every record from all of history each
time, marts are rebuilt in full, and data tests scan everything. About 4 s of CPU per build is dbt
starting and parsing. Per-model timings showed the same database work either way. The next step
would be to materialise current-version tables maintained incrementally; it was not done because a
build is under 20 s at 3.9 million rows and the change would touch every correctness rule.

## Limits

- One machine, one run per figure, synthetic data with a simple shape.
- No concurrent dashboard users were simulated.
- Row-by-row Python validation and one load lock cap ingestion throughput; no parallelism.
- Not measured beyond 3.9 million rows. Reconcile memory still grows with history.
