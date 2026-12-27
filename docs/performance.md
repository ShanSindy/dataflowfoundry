# Performance

Measured on 2026-12-11 with `python scripts/benchmark.py --profile <name> --out results.json`,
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
| Generate source files | 0.7 | 5.2 (194 MB) | 20.4 (478 MB) |
| Verify manifests and checksums | 0.4 | 0.4 | 0.6 |
| Parse and validate only | 0.4 | 3.4 (25 MB) | 12.1 (25 MB) |
| Ingest everything but the last day | 4.0 | 29.3 (124 MB) | 83.7 (146 MB) |
| First warehouse build and data tests | 3.9 | 5.9 | 15.3 |
| Ingest one more day | 0.9 | 1.6 | 3.5 |
| Incremental build | 4.0 | 5.5 | 12.1 |
| Full rebuild | 4.1 | 6.0 | 16.4 |
| Reconcile (measured 2026-12-26) | 1.3 (133 MB) | 4.8 (429 MB) | 19.6 (997 MB) |

Ingestion runs at about 37,000 rows a second on the standard profile and 46,000 on the extended one.
Validation is about an eighth to a seventh of ingestion time; the rest is mostly database work
and writing files. The database container's memory peaked at 258 MB, 1.2 GB and 2 GB (its limit,
which includes file cache). The extended ingest has measured between 75 and 87 s across two days, so
do not read much into a single run of it.

## Dashboard queries

Server execution time of all 32 chart aggregates, five runs each, as the BI role:

| Profile | Median | Slowest |
|---|---|---|
| small | 0.1 ms | 0.5 ms |
| standard | 0.2 ms | 1.8 ms |
| extended | 0.6 ms | 4.8 ms |

The marts are small summary tables, which is why. This does not include Superset's own work or the
browser.

## Repeated runs

Three more rounds of ingest and build with no new data left the database size, the data volume and
the run log unchanged on every profile.

## Findings

**Reconciliation memory, fixed.** It used to turn every record into a Python object: 19.5 s and
1,508 MB on the extended profile, heading for the 2 GB limit at around five million rows. Keeping the
data columnar and reading only the needed columns brought that to 3.3 s and 685 MB.

**Comparing every fact row costs time and memory, accepted.** Totals alone missed figures filed under
the wrong line, product or warehouse. Recomputing every fact row and matching it in the database took
extended reconciliation from 3.9 s and 683 MB to about 18 to 20 s and 940 to 1,000 MB. Arrow's default
allocator made it worse (1,150 to 1,270 MB) because it keeps what it frees, so the package now selects
the system allocator. The process limit is 2 GB, so this profile has about half of it free. Memory
grows with the data, and at this rate the limit would be reached somewhere near 7 to 8 million source
rows; that is an extrapolation, not a measurement.

**Incremental builds were slower than full rebuilds, partly fixed.** Two causes were measured:

- PostgreSQL's just-in-time compiler. The planner overestimated row counts on the warehouse queries,
  so it compiled queries that run briefly; in one fact model compilation took 6.3 s, summed over
  parallel workers. The database now starts with `jit=off`.
- The staging views worked out the current version of every record in all of history before the
  incremental facts filtered to changed orders. The facts now apply that filter before choosing
  current versions, with the same rule.

Median of three builds, in seconds, each starting from a copy of the same database state, on the same
new day of data (1,624 of 234,420 orders changed on the extended profile):

| | standard incremental | standard full | extended incremental | extended full |
|---|---|---|---|---|
| Before | 6.4 | 5.9 | 17.2 | 15.1 |
| JIT off only | | | 13.6 | 14.0 |
| Early filter only | | | 14.3 | 15.1 |
| Both | 5.3 | 5.7 | 11.8 | 13.9 |

Every variant produced identical mart contents, and incremental matched full. On the extended profile
an incremental build is now 15% faster than a full one and 32% faster than before; on the standard
profile the difference between the two is small. Do not count on JIT off to speed up full rebuilds:
they came out faster in this comparison and slower in a repeat of the whole benchmark.

**What is left.** An incremental build still costs most of a full one. dbt parsing alone is about
2.7 s whatever the data, every data test scans the whole table, and the summary marts are rebuilt in
full. Maintaining those incrementally would touch every correctness rule and was not done for a build
of about 12 s at 3.9 million rows. No indexes were added to the marts: nothing measured pointed to
them.

## Cost of checking before publishing

Measured on 2026-12-26, one run per figure on the same machine. "Before" is `main` at `0aa305f`,
which published each model as dbt built it. "After" is
[audited publication](decisions/0004-audited-publication.md) with row-by-row reconciliation. The
tables above predate publication.

| | standard before | standard after | extended before | extended after |
|---|---|---|---|---|
| First build | 6.1 s | 10.4 s | 14.1 s | 31.3 s |
| Incremental build | 5.7 s | 11.1 s | 12.0 s | 32.9 s |
| Full rebuild | 6.3 s | 10.4 s | 14.3 s | 36.4 s |
| Peak memory of the build process | 145 MB | 416 MB | 145 MB | 931 MB |
| Database size after loading | 276 MB | 277 MB | 933 MB | 932 MB |

Where it goes: `transform` now runs reconciliation before publishing. On its own that takes 5.1 s
and 409 MB on standard, 19.8 s and 1,003 MB on extended, and it accounts for nearly all the added
memory; dbt still peaks at about 145 MB. The rest is a copy of the incremental facts and the extra
line-level change detection, whose separate shares were not measured. Within reconciliation the time
is mostly the database matching rows, the inventory snapshots and order lines above all.

An incremental build now costs about as much as a full one. The DAG also runs `reconcile` again on
what was published, so that work happens twice. Ingestion and dashboard query times did not change
beyond noise. The database container reached 1.8 GB on standard and its 2 GB limit on extended, which
includes file cache. Reconciliation memory grows with history, so it now bounds `transform`.

## Cost of purchasing

Measured on 2026-12-26, `main` with contract version 1 data against purchasing with version 2 data,
same profile and seed, one run each. The purchasing runs are on the code after review; the `main` runs
were made earlier the same day, not back to back. Version 2 also changes how retail stock is
replenished, so the retail rows are similar rather than identical.

| | small main | small purchasing | standard main | standard purchasing | extended main | extended purchasing |
|---|---|---|---|---|---|---|
| Source rows | 103,930 | 112,433 | 1,079,007 | 1,185,537 | 3,861,833 | 4,320,848 |
| First build | 6.3 s | 5.4 s | 11.7 s | 11.8 s | 41.4 s | 40.2 s |
| Incremental build | 6.5 s | 5.6 s | 12.5 s | 12.5 s | 40.4 s | 39.5 s |
| Full rebuild | 6.4 s | 5.4 s | 11.3 s | 11.9 s | 39.1 s | 39.3 s |
| Reconcile | 1.5 s | 1.6 s | 5.3 s | 6.3 s | 19.7 s | 21.0 s |
| Peak memory of the build | 145 MB | 145 MB | 418 MB | 436 MB | 993 MB | 987 MB |
| Database size after loading | 41 MB | 47 MB | 277 MB | 306 MB | 932 MB | 1,045 MB |

Purchasing does more work than `main`, so the cells where it is faster show noise, not a speed-up. An
earlier purchasing run the same day was up to 4 s slower on standard and extended, and `main`'s own
extended incremental build measured 32.9 s and 40.4 s. Differences under about a quarter on this
machine say little. Reconciliation is slower and the database larger, by about a tenth on extended.
The database container reached 1.8 GB on standard and its 2 GB limit on extended, which includes file
cache.

A one-row correction, ingested and published, took 10.0 s and 31.0 s on `main` and 16.0 s and 33.7 s
with purchasing (standard and extended; measured before the plan fix below and the review changes, and
not repeated). The swap that publishes usually takes under 0.1 s; once it took 2.0 s, waiting for a
lock. Dashboard queries (42 chart aggregates) have a median of 0.6 ms or less and a slowest of 7.2 ms
on extended.

**A first build ran for 93 s in one model, fixed.** On the extended profile the first build took
119 s, 93 s of it in `fct_purchase_order_line`. After its window and `DISTINCT ON` steps the planner
expects a few dozen rows where there are thousands, and chooses nested loops; analysing the tables
does not change that. On the standard profile the query took 6 to 8 s with them and 0.3 s without.
The two purchasing facts now rule nested loops out, and the extended first build took 38 s.

## Limits

- One machine, one run per figure, synthetic data with a simple shape.
- No concurrent dashboard users were simulated.
- Row-by-row Python validation and one load lock cap ingestion throughput; no parallelism.
- Not measured beyond 4.3 million rows. Reconcile memory still grows with history.
