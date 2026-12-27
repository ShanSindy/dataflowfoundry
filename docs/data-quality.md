# Data quality rules

## Failures that stop the whole delivery
Nothing from the delivery is loaded; the failure class is recorded in `ops.delivery` and `ops.run`.

| Class | Meaning |
|---|---|
| invalid_source | Folder name is not `YYYY-MM-DD[-suffix]`, folder absent, or a symbolic link |
| manifest_error | Manifest missing, malformed, wrong contract version, or does not match the folder |
| integrity_error | A file is missing, truncated, altered, over 1 GB, or its row count differs |
| schema_error | CSV header differs from the contract, the file is not readable UTF-8, or a JSON line exceeds 65,536 characters |
| quality_threshold | More than 5% of rows rejected (the quarantine file is still written) |
| conflict | This delivery name was already loaded with different content |
| database_error | The database refused or lost the load (only the SQLSTATE is recorded) |
| storage_error | A file could not be read or written, for example because the disk is full |

## Rules that quarantine one row
Each rejection records delivery, file, line, rule and the record.

| Rule | Meaning |
|---|---|
| missing_required | A non-nullable value is empty |
| bad_id, bad_integer, bad_money, bad_date, bad_timestamp, bad_text, bad_type | Wrong form. Money is digits with exactly two decimals; timestamps are `YYYY-MM-DDTHH:MM:SSZ` |
| below_minimum, above_maximum | Outside the allowed range, for example a quantity under 1 |
| unknown_value | Not one of the allowed values |
| unsupported_currency | Not USD |
| from_the_future | `updated_at` or `snapshot_date` is after the delivery date |
| discount_exceeds_line | Discount larger than price times quantity |
| delivered_before_shipped | Delivery time earlier than shipment time |
| cancelled_exceeds_ordered | A purchase order line cancels more than it ordered |
| received_before_dispatched | Inbound receipt time earlier than dispatch time |
| received_after_update | Inbound receipt time later than the record's own `updated_at` |
| wrong_sign | Stock movement sign does not match its type |
| unknown_reference | Referenced record is not in this or an earlier delivery |
| duplicate_row | Same key, `updated_at` and values as a record already accepted |
| conflicting_version | Same key and `updated_at`, different values; the first accepted version is kept |
| wrong_field_count, bad_json, unexpected_fields | The line cannot be read as a record |

## Observations (not rejected)
Late rows: accepted records whose `updated_at` is before the delivery date, counted per delivery.

## Schema evolution
The contract has a version number and the manifest must match it. A new or removed CSV column, or an
unknown JSON field, is refused rather than ignored. Accepting a changed source means changing
`contracts.py`, adding a migration and raising the version.

| Version | Adds | Older deliveries |
|---|---|---|
| 1 | Retail sources | - |
| 2 | Four [procurement](procurement.md) files | Version 1 still loads unchanged |

- **Upgrade:** run `migrate` (adds four staging tables, changes no existing one), rebuild the images,
  then `transform --data <lake> --full-refresh`. Version 1 history leaves the procurement models empty.
- **A sender on the wrong version:** a delivery naming an unsupported version, or a version 1 delivery
  containing a version 2 file, is refused as `manifest_error` before anything is loaded.
- **Rollback:** first move every version 2 delivery folder out of the inbox, and have the sender
  return to version 1. Then run the earlier release. It ignores the extra staging tables and no longer publishes the
  procurement models, so drop the purchasing tables left in `marts`. A version 2
  folder left in the inbox stops the run there, even one already loaded, because the earlier release
  reads each manifest first; later deliveries are then not loaded.
- **Recovery:** restore a [backup](recovery.md) taken before the upgrade. The raw copies are kept
  unchanged, but only this release or a later one can reprocess a version 2 copy.

## Corrections and late data
A delivered folder is never edited and reloaded. A correction is a new delivery
(`2026-01-05-fix1`) carrying the record with a later `updated_at`. A record that refers to something
not yet delivered is quarantined; after the missing data arrives, run
`ingest --delivery <name> --reprocess` to rebuild that delivery from its raw copy.
