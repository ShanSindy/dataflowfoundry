# Interview preparation notes

Be accurate about authorship: this project was built with AI assistance. Present
only what you can explain yourself; open the code behind each answer before relying on it.

| Likely question | Core of the answer | Where to look |
|---|---|---|
| How is loading idempotent? | A delivery is identified by name and content checksum; one transaction under a lock replaces everything it owns | `load.py`, decision 0002 |
| How do late records work? | The watermark is commit order (`load_seq`), not source time; current version is the newest `updated_at` | `warehouse/macros/dff.sql` |
| Why not upsert rows? | Lineage and undo: every staging row knows its delivery and line | decision 0002 |
| How do you know the numbers are right? | dbt tests, plus a second implementation over the Parquet files that must agree, plus hand-calculated scenario tests | `reconcile.py`, `test_warehouse.py` |
| Why integer cents? | Floating point cannot represent decimal money exactly | `money.py` |
| Why a type 2 product dimension only? | Margin needs the cost at order time; nothing else needs history | `dim_product.sql` |
| What broke while you built it? | Hostile JSON crashed the parser; reconcile memory grew with data; scripts and DAG disagreed on the data root and only a restore showed it; a fresh clone could not start Superset, and only a clean start showed it | tests, `performance.md`, `verification.md` |
| What would you change first? | Incremental builds still cost most of a full one; what was measured and fixed so far | `performance.md` |
| How is it secured? | Roles per job, read-only BI, internal networks behind a forwarder, hardening checked at runtime; and what is still open | `security.md` |
| Why not Spark or Kafka? | No requirement: millions of rows in batches fit one PostgreSQL | decision 0001 |

## Practise showing
1. The demonstration in [demo.md](demo.md).
2. Tracing one dashboard number back to a source file line.
3. Breaking a delivery and explaining the failure class.
