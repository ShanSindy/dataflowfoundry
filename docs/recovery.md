# Failure recovery, backup and restore

## Drills

`python scripts/drills.py --out drills.json` builds a disposable stack with the standard dataset,
breaks it in each of these ways and stops at the first expectation that does not hold. Run of
2026-12-10, all passing:

| What was done | What happened |
|---|---|
| Ingestion container killed part way | 21 of 100 deliveries complete, none partial; running again loaded the other 79 in 17.5 s |
| The same load repeated | Nothing changed |
| Database stopped | Exit 75 (retryable), nothing changed |
| A file altered; a file removed | `integrity_error`, nothing changed |
| Data written to a 64 KB filesystem | `storage_error`, nothing loaded, no unfinished run record |
| Two ingestions started together | Each of the 50 deliveries loaded exactly once |
| Warehouse build killed part way | Running it again succeeded and reconciled |
| A wrong stock figure delivered | Build failed naming `assert_snapshot_matches_movements` |
| A correction delivered | Build succeeded and reconciled |

Retries under Airflow, including a task killed while running and a database that refused
connections for three attempts, are in [orchestration.md](orchestration.md). Late records are
covered by the warehouse tests and are present in every generated dataset.

The disk-full case uses a tiny temporary filesystem so that no real disk is filled. It shows how the
pipeline reacts to a failed write, not how PostgreSQL behaves when its own disk fills.

## The computer sleeping during a run

Observed once, unplanned, on 2026-12-10: Windows slept 34 seconds into `ingest` and woke 1 h 57 min
later. The load process carried on and loaded all 150 deliveries, but Airflow's token for that
attempt had expired, so the attempt was recorded as failed with a duration of 7,039 s. Airflow
retried; the second attempt found everything loaded and took 1.7 s; the build and reconciliation
then succeeded. No action was needed.

## What to do after a failure

| Symptom | Action |
|---|---|
| Interrupted run, database restart, exit 75 | Run the same command again |
| `integrity_error`, `manifest_error`, `schema_error` | Get the delivery re-sent, then run again |
| `quality_threshold` | Read the quarantine file; the source needs fixing |
| `conflict` | The source changed a delivery already loaded; send the change as a new delivery |
| `storage_error` | Free space, then run again |
| A data test or reconciliation fails the build | Nothing is published; dashboards keep the last good build. Fix the data with a correction delivery. If it was a `--full-refresh`, repeat it as one |
| An `*_attribution` or `line_*` check fails and the source files are right | Run `transform --full-refresh`. The published facts hold a row that no incremental build will revisit, typically after an upgrade or after reprocessing removed a record |

A correction is a delivery **dated after** the one it corrects, carrying a later `updated_at`. A
delivery cannot contain a version dated after itself, and an older version is stored but ignored.

## Backup and restore

```sh
python scripts/backup.py create --out ../backups/2026-12-10
python scripts/backup.py restore --from ../backups/2026-12-10 --project dataflowfoundry-restore
```

A backup is a `pg_dump` of the warehouse database, an archive of the data volume and a manifest with
checksums and six control values. Restore verifies the checksums, refuses a project that already
holds data, restores, compares the control values and runs reconciliation.

Performed on 2026-12-10 with the standard dataset (150 deliveries, 1,077,808 accepted rows):

| | |
|---|---|
| Backup time and size | 6.8 s; 25 MB dump and 199 MB data archive |
| Restore time into an empty project | 10.7 s |
| Control values and 10 reconciliation checks | all equal |
| Loading again on the restored copy | 150 already loaded, nothing changed |
| Backup with one byte altered | refused before anything was restored |

Performed again on 2026-12-27 across the contract version 2 upgrade, on the `standard` profile in
throwaway projects:

| What was done | Result |
|---|---|
| Version 1 history (50 days) on the release before purchasing, then `migrate` | Existing tables unchanged, row for row |
| Version 2 loaded; backup; restore into an empty project (100 days) | Every `staging` and `marts` table identical |
| Full rebuild of the restored copy, then more deliveries | Published; incremental equalled a full rebuild apart from `load_seq` |
| [Rollback](data-quality.md#schema-evolution) to the earlier release, then 15 version 1 days | Published and reconciled |
| Upgrade again | Published and reconciled |
| Pre-upgrade backup restored with the earlier release | Identical to the state backed up |

The Superset step was rehearsed on 2026-12-28 with the `fixture` profile in a throwaway project, from
this release back to the one before purchasing and forward again. Deleting only the dashboard left
charts and datasets pointing at dropped tables, so the step now removes them; after it every remaining
chart returned data, and upgrading again restored all six dashboards. The deletions were made through
Superset's API, not by clicking through its interface.

Not included: secrets (the restore uses those on the machine), Airflow run history, and Superset
state, which is recreated from code. Backups are not encrypted and not scheduled, and keeping them
on the same disk as the data protects against mistakes, not against losing the disk.
