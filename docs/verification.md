# Integrated verification

One end-to-end run from a fresh clone with no secrets, empty volumes and images built without cache.
Commit `6258f80`, tree `a1f4830`, 11 December 2026. Docker Engine 29.10.1, Compose 5.8.1, 20 CPUs,
16 GB host memory. It used separate disposable Compose projects and removed them afterwards.

All 25 checks passed.

| Step | Result |
|---|---|
| Quality gates in the clone | 203 tests, 97% coverage |
| Start from empty volumes | Both profiles healthy |
| Isolation, hardening and secret checks | No failures |
| Initial run through Airflow, 143 deliveries | 1,017,114 rows loaded, 1,143 rejected |
| The same run again | Nothing duplicated |
| Incremental run, 7 held-back deliveries | Totals reached 150 deliveries, 1,077,808 rows |
| Injected defects | 1,199 injected, 1,199 rejected, 1,199 lines in quarantine |
| Database access refused during a run | Task retried and succeeded on the second try; totals unchanged |
| Reconciliation | 10 totals equal |
| Dashboards, before and after the increment | 32 charts rendered; 10 headline values equal to the fact tables |
| Backup and restore into a separate project | Verified |
| Shut down and start again | Same data; checks still pass |

| Timing | Seconds |
|---|---|
| Build all images without cache (base images already downloaded) | 100 |
| Start from empty volumes | 39 |
| Initial orchestrated run | 45 |
| Incremental orchestrated run | 15 |
| Backup / restore | 7 / 12 |
| Restart with existing data | 31 |

The backup was 224 MB. Timings are single measurements on one machine. Row counts, totals and
headline values were identical to those of a run made before the incremental-build changes.

## What earlier attempts found

| Attempt | Stopped at | Cause | Outcome |
|---|---|---|---|
| 1 | Startup | Superset setup read mart tables that no pipeline run had created yet | Product defect, fixed |
| 2 | Dashboards | Build history was always one run behind, and failed loads were hidden until the next build | Product defect, fixed |
| 3 | Retry check | The verification script misread Airflow's per-try rows | Script defect, fixed |

A further launch failed before running any check because the script was given a wrong clone path.

Neither product defect was visible in CI or in a long-running development deployment at the time. CI
now has a second job for this, `python scripts/smoke.py`: it starts from empty volumes, checks that
Superset provisions all five dashboards, runs the DAG once on a small dataset, checks that every
chart query returns data and that build history is current, and repeats the load to show totals do
not change. Removing the warehouse setup step makes it fail with the original clean-start error. It
does not render dashboards or run the Airflow scheduler, so still repeat the full run after changing
`compose.yaml`, an image or the warehouse models.

The verification script drives a local Chrome and is kept with the maintainer's local evidence, not
in this repository. It was run by the same author as the code; it is not an independent review.
