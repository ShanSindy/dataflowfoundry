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
- A reader sees the previous build or the new one.
- No new privileges, schemas or migrations; an existing deployment adopts it on its next build.
- Every incremental build first copies the published facts, and both copies exist while it runs.
- Publication waits for running dashboard queries, and gives up after 90 seconds (retryable).
- One failing check holds back every dashboard, including those it does not concern.
- A new BI-visible model must live in `models/core` or `models/marts`.
