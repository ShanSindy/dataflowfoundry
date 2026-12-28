# Data quality rules

## Failures that stop the whole delivery
Nothing from the delivery is loaded; the failure class is recorded in `ops.delivery` and `ops.run`.

| Class | Meaning |
|---|---|
| not_found | Nothing in the inbox has this name, for example a mistyped one |
| invalid_source | Folder name is not `YYYY-MM-DD[-suffix]`, or the folder or a file is a symbolic link |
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
  A purchase order raised before the sender moved to version 2 is unknown unless the sender delivers
  it: lines and shipments that name it are quarantined as `unknown_reference`, and count towards the
  delivery's rejection limit. Have the sender include every open order in its first version 2 delivery.
  Version 1 had no purchase orders, so this release cannot reconstruct them.
- **Records set aside for a missing order:** they are listed in data quality and kept with the raw
  copy. Have the sender deliver the order and its lines in a delivery of their own, then:
  1. Load that delivery by name, `ingest --delivery <orders>`. Plain `ingest` stops at a refused
     delivery and never reaches a later folder.
  2. Then, oldest first, for each delivery that was refused or had records set aside: run
     `ingest --delivery <name>` if it was refused, or `ingest --delivery <name> --reprocess` if it
     loaded. Order matters: a shipment's items are set aside again if its header has not come back.
  3. Run `ingest`, then `transform`.
- **A sender on the wrong version:** a delivery naming an unsupported version, or a version 1 delivery
  containing a version 2 file, is refused as `manifest_error` before anything is loaded.
- **Rollback:**
  1. Take a [backup](recovery.md), and have the sender return to version 1.
  2. Move every version 2 delivery folder out of the inbox. One left there stops the run at that
     folder, even if already loaded, because the earlier release reads each manifest first.
  3. Rebuild the images from the earlier release and run it. It loads and publishes version 1
     deliveries, ignoring the purchasing tables in `staging`.
  4. Drop the purchasing tables left in `marts`, which otherwise stay readable with old figures:
     `dim_supplier`, `fct_purchase_order_line`, `fct_receipt_line`, `mart_supplier_performance`,
     `mart_outstanding_purchase_orders`, `mart_receiving_daily`, `mart_purchasing_exceptions`, and the
     views `mart_data_history`, `mart_data_status` and `mart_data_sources`.
  5. In Superset, delete the Supplier performance dashboard, then the charts and then the datasets
     that point at the tables and views dropped in step 4. The earlier release removes none of them,
     and deleting the dashboard alone leaves them behind.

  Upgrading again works the same way as the first time, including the note about unknown orders:
  orders raised while on version 1 are not in the database.
- **Recovery:** restore a [backup](recovery.md) taken before the upgrade, using the earlier release.
  To restore it with this release instead, `restore` stops at its final reconciliation because the
  purchasing tables do not exist yet; then run `migrate` and `transform --data <lake> --full-refresh`
  in that project. Raw copies of version 2 deliveries can only be reprocessed by this release or a
  later one.

## What operators are told
The data operations dashboard keeps what happened apart from how things are now.

| Status of a delivery | Meaning |
|---|---|
| clean | Loaded with no quarantined rows, and the inbox folder was intact when last checked |
| records quarantined | Loaded, some rows set aside, folder intact |
| source missing, source invalid, source changed | Loaded, but the folder is now gone, fails its manifest, or differs from what was loaded. The loaded data and the raw copy are unaffected |
| source not checked | Loaded before folders were recorded, and not looked at since |
| refused | Not loaded, and nothing has resolved it |
| refused, correction loaded | A `<date>-suffix` delivery for the same date loaded after the refusal. This is inferred from the name |
| refused, folder removed | The folder is gone and nothing shows it was corrected. Still counted as unresolved |
| waiting to load | Seen in the inbox and not yet tried, usually behind a folder that failed |
| withdrawn before loading | Seen in the inbox, never tried, then removed |
| name not found | Every attempt named something that does not exist. Not counted as a refusal |
| unfinished attempt | An attempt started and recorded no outcome: still running, or its process died |

A correction sent under a later date is not recognised, so its refusal stays listed. An inbox that
is missing or empty shows every delivery's source as gone. Folders are looked at by `check-source`, the first task of a run, and by `ingest`. A folder changed
between checks shows its last observed state until the next one; `source_checked_at` says when that
was. Every change of state stays in `ops.source_state`, and every attempt in `ops.run`.

A refused delivery can be sent again under the same name only if no raw copy was kept of it (a
manifest, checksum or file problem) or its content is unchanged. Otherwise send a correction.

| State of what dashboards show | Meaning |
|---|---|
| validated | The newest check of this publication against the files passed |
| unchecked | Published without being held against the files |
| failed validation | A later `reconcile` of this publication failed |
| nothing published | No publication has been recorded |

A `reconcile` run while loads are waiting to be published compares newer files with older figures, so
it judges no publication. The last validated publication and the last build result (`published`,
`held back` or `build error`) are shown beside the state. A build killed outright records no result.

## Corrections and late data
A delivered folder is never edited and reloaded. A correction is a new delivery
(`2026-01-05-fix1`) carrying the record with a later `updated_at`. A record that refers to something
not yet delivered is quarantined; after the missing data arrives, run
`ingest --delivery <name> --reprocess` to rebuild that delivery from its raw copy.
