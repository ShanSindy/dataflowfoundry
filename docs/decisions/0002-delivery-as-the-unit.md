# 0002. The delivery is the unit of loading, retry and lineage

Date: 2026-12-10. Status: accepted.

## Context
Batches get re-sent, runs get interrupted, corrections arrive late, and a daily schedule revisits
everything already loaded.

## Decision
- A delivery is a folder with a manifest of names, sizes, row counts and checksums.
- Its content is copied unchanged to raw storage before anything is parsed.
- One database transaction, under one advisory lock, replaces everything belonging to it.
- A delivery already loaded is skipped by identifier; the same identifier with different content is
  refused. Corrections are new deliveries carrying newer `updated_at` values.
- Each successful load gets `load_seq`, assigned in commit order. Incremental models use it as the
  watermark, not a source timestamp.

## Reasons
Source timestamps cannot be a watermark: late records are older than data already processed.
Row-level upserts would make "which batch produced this value" hard to answer and a partial failure
hard to undo.

## Consequences
- Re-running any step is safe, which keeps orchestration retries simple.
- One lock means deliveries load one at a time. Measured throughput makes that acceptable here.
- Staging keeps every version of a record and grows with deliveries.
- Removing records requires reprocessing and a full rebuild; there are no delete markers.
