# 0004. Publish the warehouse only after it passes its checks

Date: 2026-12-26. Status: accepted.

## Context
dbt replaced each table in `marts` as soon as it had built it. A failed data test left some
dashboards on the new, rejected figures and others on the old ones. Reconciliation ran after all of
them were already visible.

## Decision
Build candidates in the `warehouse` schema, run the data tests and reconciliation against them, then
move them into `marts` with `ALTER ... SET SCHEMA` in a single transaction.

## Alternatives
| Option | Why not |
|---|---|
| Rename a whole schema into place | Needs `CREATE` on the database for the transform role, and default grants follow the schema rather than its name |
| Two schemas used alternately, never copying | The idle one is a build behind, so after a full refresh it can bring removed rows back |
| Views in `marts` pointing at versioned tables | More objects and clean-up for the same guarantee |
| dbt `--fail-fast` or ordering tests earlier | Narrows the window but still publishes part of a build |

## Consequences
- A single query under PostgreSQL's default isolation sees the previous build or the new one. Two
  queries, such as two charts, can straddle a publication. A `REPEATABLE READ` transaction that
  began before it sees the new tables as empty; Superset does not use that level.
- No new privileges, schemas or migrations.
- **Upgrading:** the first build must be `transform --full-refresh`. Incremental builds start from the
  published facts, so a row an earlier release left in the wrong place is carried forward, fails
  reconciliation and holds back every later build until the facts are rebuilt.
- Every incremental build first copies the published facts, and both copies exist while it runs.
- Publication cannot replace a table that is being read. It waits at most 200 ms for each lock that would
  block readers, then releases them all and tries again, for 90 seconds in total (then retryable). Continuous long
  queries can therefore postpone it.
- Autovacuum on a table being replaced is waited out first, for up to 5 seconds, under a lock that
  does not block readers; that is long enough for PostgreSQL to cancel it.
- dbt is killed with its parent, so it cannot change candidates after the lock is gone.
- `init-warehouse` creates missing tables empty and never fills them.
- One failing check holds back every dashboard, including those it does not concern.
- A new BI-visible model must live in `models/core` or `models/marts`.
