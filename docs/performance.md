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

## Reducing the cost of checking

Measured on 2026-12-27 on the `extended` profile with contract version 1 data (3,861,833 source rows),
so that every version loads identical files. For each version the database was copied after the last
day had been ingested and before it was built; each run restored that copy, restarted the database and
built, five times. Medians, with the range of times:

| Purchasing data: none in any column | `0aa305f`, before checks | `4d899bf`, first gate | `b278db6`, `main` before the purchasing warehouse | `35a0e0d`, integrated `main` | this change |
|---|---|---|---|---|---|
| Incremental build | 13.5 s | 28.2 s | 34.5 s | 34.2 s | 26.2 s |
| Range | 12.2-13.9 | 24.9-29.8 | 31.6-41.6 | 33.2-37.5 | 25.5-27.0 |
| Largest pipeline process | 144 MB | 688 MB | 932 MB | 935 MB | 521 MB |
| Pipeline container peak | 192 MB | 708 MB | 897 MB | 912 MB | 609 MB |
| Database container peak | 574 MB | 719 MB | 1,107 MB | 1,097 MB | 1,329 MB |
| Database CPU time | 20 s | 21 s | 31 s | 31 s | 27 s |
| First build, one run | 19.2 s | 19.9 s | 45.4 s | 41.3 s | 22.5 s |

Database peak memory varies widely between runs: 1,078 to 1,533 MB on integrated `main` and 1,093
to 1,486 MB with this change, so the difference in medians is weaker evidence than it looks. With
purchasing data the median was 1,398 MB (1,257 to 1,766). Run repeatedly without restarting the
database, the container reaches its 2 GB limit, both on `main` and with this change.

`0aa305f` published without checking. Its build plus a separate `reconcile` took 18.2 s and 698 MB.
"Largest pipeline process" is the highest resident memory of any one process. The container peaks are
the kernel's figure for the whole container, file cache included. The increment is one day of 8,295
rows; the number of keys it touched was not counted. Ingesting it takes a further 4 to 5 s on every
version. Standalone `reconcile` went from 22.9 s and 1,002 MB on `main` to 17.1 s and 505 MB.

The figures quoted elsewhere come from these configurations:

| Figure | Code | Data | Purchasing |
|---|---|---|---|
| 34.2 s, "integrated" | `35a0e0d` | version 1 | code present, no purchasing data |
| 26.2 s | this change | version 1 | code present, no purchasing data |
| 33.8 s (below) | this change | version 2 | with purchasing data |
| not measured | `35a0e0d` | version 2 | with purchasing data |

So the five-run method has no before-and-after figure for this change on data with purchasing. The
single-run figures under "On the smaller profiles" below use version 2 data.

**What the time was.** Single profiling runs of `main`, whose raw output was not kept, showed that publication itself takes 0.05 s. Reconciliation
took 20 s after a 12 s build: 9 s matching rows in the database, 4.5 s recomputing facts, 3 s
recomputing totals and 3 s copying. The row-by-row check is not the whole regression: the first gate,
which had none, already took 28 s here (its publication copied every row, 9 s of that).

**What changed.** No check was removed or narrowed.

- The file side of reconciliation reads only the delivery list and the validated files, so it now runs
  while dbt builds. The comparison still waits for the build.
- Each fact is matched in one grouped pass over both sides instead of `EXCEPT ALL` in each direction,
  with `work_mem` raised to 256 MB for that transaction so it does not spill. On the largest facts
  this took the matching from 8.7 s to 2.9 s.
- glibc is told to return large freed blocks to the system. On its own this halved reconciliation's
  peak with no change in time.

**What it costs.** The database holds the recomputed facts in temporary tables at the same time rather
than one after another, and the comparison may use 256 MB of `work_mem` for each grouping step (hash
operations up to twice that). Its peak memory is higher; how much of the rise is due to each was not
measured. The build and the recomputation compete for
CPU: dbt's part went from 12 to 16 s.
With all facts held at once, the `extended` database (in a single check, not kept) grew by about 370 MB while the check ran, on
top of the candidate copies; a full disk was not tested. A failed or interrupted build waited for the whole recomputation
before returning (changed below), and a recomputation that fails is reported only once dbt is done. The
allocator thresholds can be overridden with `MALLOC_MMAP_THRESHOLD_` in a command-line run; no test
guards the memory gain.

On the smaller profiles (one run each, `benchmark.py`, version 2 data) incremental builds went from
5.6 to 5.0 s (`small`) and 12.5 to 8.4 s (`standard`), and the build's largest process from 145 to
144 MB and 436 to 216 MB.

**The targets.** Memory is below the 688 MB of the first gate. The time target of 16.7 s is not met:
this change takes 26 s. (16.7 s was the first gate as measured earlier; in this comparison the same
commit took 28 s.) The recomputation is now what the build waits for.

Tried and not adopted, incremental build in seconds. Medians of three runs, except "this change" on
2 CPUs, which is the five-run figure above. Version 1 data:

| | 2 CPUs | 4 CPUs (`DFF_CPUS=4`) |
|---|---|---|
| This change | 26.2 | 23.9 |
| Totals also computed on a second thread | 28.3, up to 760 MB | 16.8, ranging 15.5 to 22.0, 656 MB |

With purchasing data (version 2) the result differs: on 2 CPUs the second thread took 27.7 s against
33.8 s, using up to 811 MB, and on 4 CPUs 23.7 s against 26.0 s. It was not adopted because it raises
pipeline memory past the target, and on version 1 data at 2 CPUs it was slower.

More CPUs need no code change.
Going much further would mean checking only the keys a build touched, with the full comparison run
periodically. That would let a misplaced row outside those keys reach dashboards until the next full
run, so it was not done.

**Purchasing has a cost.** The same code (this change) and profile with and without purchasing data:

| | Version 1 | Version 2 |
|---|---|---|
| Source rows | 3,861,833 | 4,320,848 |
| Incremental build, median of 5 | 26.2 s | 33.8 s |
| `reconcile`, median of 3 | 17.1 s | 21.7 s |
| First build, one run | 22.5 s | 33.1 s |
| Largest pipeline process | 521 MB | 515 MB |
| Database after loading | 934 MB | 1,035 MB |

Version 2 adds 65,366 order lines and 72,532 receipt lines to the warehouse. Most of the extra time is
reading the purchase history to recompute them. The earlier comparison above, which found build times
within noise, was wrong about this: it set different code against each other. Dashboard queries on
version 2 have a median of 0.7 ms and a slowest of 7.1 ms.

## Fewer reads when checking

Measured on 2026-12-28 on the `extended` profile. Each contract version has one snapshot of the
database, taken after the last day was ingested, and every build restored that snapshot, so only the
pipeline image differs. "This change" was measured at `aeb62c4`, before the last changes to how an
interrupted or failed build stops, which a successful build does not run. Runs rotated through the versions; five each, medians with ranges. 2 CPUs and
2 GB per container, PostgreSQL 18, with another project's containers and this project's own idle stack and
test database also running.

| Incremental build | `main` `7e8d795` | with the two mart checks | this change |
|---|---|---|---|
| Version 2 (with purchasing) | 30.2 s (28.5-34.7) | 29.2 s (29.0-31.1) | 26.6 s (25.4-27.5) |
| Including container start | 30.9 s | 30.0 s | 27.3 s |
| Largest pipeline process | 514 MB | 512 MB | 511 MB |
| Pipeline container peak | 601 MB | 599 MB | 582 MB |
| Database container peak | 1,166 MB (1,129-1,872) | 1,174 MB (1,131-1,182) | 1,192 MB (1,171-1,216) |
| Pipeline and database CPU time | 22.4 and 30.2 s | 22.2 and 30.6 s | 17.7 and 29.9 s |
| Version 1 (no purchasing data) | 26.5 s (24.4-28.2) | not run | 23.6 s (23.1-24.1) |
| Version 1 on 4 CPUs, three runs | 23.1 s | not run | 19.9 s (19.8-19.9) |
| Standalone `reconcile`, version 2, one run | 19.6 s | 20.7 s | 16.0 s |

Ingesting the last day adds about 4.5 s whatever the build. All versions reported the same source and
warehouse figure for each of the 26 checks they share. The two mart checks cost too little to show in
these timings; `main` and the version with them differ by less than their run-to-run spread.

**What changed.** No check was removed or narrowed.

- The file totals come from the tables the recomputation has already read, instead of reading and
  sorting the same files again.
- The recomputation starts before the candidate tables are prepared, which it never depended on.
- When the build fails or is interrupted, the recomputation is told to stop. It does so at the next
  batch of rows or after the fact it is computing, and its running statement is cancelled. It is
  still waited for, so it does not outlive the call that holds the load lock.

**The target is not met:** 23.6 s against 16.7 s on version 1 data, 19.9 s on 4 CPUs. The largest pipeline
process, 511 MB, is under the 681 MB target. The build now waits mostly for dbt, whose slowest statements were the data test that
replays stock movements (5.3 s) and the order, shipment and fulfilment facts (3 to 4.5 s each).

**Looked at and not adopted.**

- Reading the purchase history once rather than three times: profiling put the extra reads at about
  half a second.
- `work_mem` of 32 or 64 MB for dbt: 23.3, 23.3 and 23.25 s, so sorts spilling is not what costs.
- Rechecking only the keys a build touched: a misplaced row outside them would reach dashboards.

Indexes and the dbt models' query plans were not studied further.

## Limits

- One machine, one run per figure, synthetic data with a simple shape.
- No concurrent dashboard users were simulated.
- Row-by-row Python validation and one load lock cap ingestion throughput; no parallelism.
- Not measured beyond 4.3 million rows. Reconcile memory still grows with history.

## Fetching what changed by index

Measured on 2026-12-28 on the `extended` profile, `main` `97dd96c` against `1a28bd6`, with the method
of the previous section (same snapshot per contract version, only the pipeline image differs,
rotated runs, medians with ranges, 2 GB per container). These runs were not made at the same time as
the tables above and should not be compared with them.

| Incremental build | `main` | this change |
|---|---|---|
| Version 1, 2 CPUs, five runs | 22.8 s (21.9-23.9) | 18.6 s (15.2-18.6) |
| Version 2, 2 CPUs, five runs | 24.4 s (22.8-24.9) | 19.1 s (18.5-21.2) |
| Version 1, 4 CPUs, three runs | 15.3 s (15.1-15.5) | 13.9 s (13.8-14.1) |
| Version 2, 4 CPUs, nine runs | 16.6 s (16.3-23.8) | 17.8 s (15.7-20.2) |
| Database CPU time, 2 CPUs, versions 1 and 2 | 22.5 and 26.1 s | 19.4 and 23.6 s |
| Largest pipeline process, 2 CPUs | 508 and 514 MB | 507 and 514 MB |
| Database container peak, 2 CPUs | 1,066 and 1,215 MB | 1,040 and 1,264 MB |

All 28 reconciliation figures were equal between the two versions.

**What the time was.** dbt timings and `auto_explain` showed two things. Finding the changed orders
read whole staging tables, about 4 of the 5 to 6 seconds of each order fact. And publication waited
about 4 s: it locks each candidate, autovacuum was still vacuuming the copied facts, and PostgreSQL
cancels it only after the waiter has blocked for `deadlock_timeout`, one table at a time.

**What changed.** New rows and their records are fetched by index; the snapshot fact picks current
versions only for the dates of new records; `dim_date` reads the snapshot range from the index; the
stock replay test sorts its ids byte by byte; and copied facts are not vacuumed for inserts.

**Not shown.** 16.7 s is not met on 2 CPUs (18.6 s and 19.1 s). 4 CPUs is a different allocation,
not evidence for the 2-CPU target. For version 2 on 4 CPUs there is no demonstrated gain: `main` took
about 16.4 s when publication did not wait and 22.5 s when it did, this change between 15.7 and
20.2 s. Its slower runs were not explained; in a few instrumented builds the Python recomputation,
which this change does not touch, varied from 12 to 15 s and finished last.

**Large incremental builds.** With the facts emptied, so that every order is new, this change built
in 39 s. `main` failed the same case once with `could not resize shared memory segment` (the
database container has Docker's default 64 MB of `/dev/shm`). That can happen on a first build that
follows `init-warehouse` without `--full-refresh`.
