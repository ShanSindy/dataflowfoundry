# Architecture

```mermaid
flowchart LR
  G[Source generator] --> I[(inbox: one folder per delivery)]
  I --> N[Ingest: verify manifest, store] --> R[(raw: immutable copies)]
  R --> V[Validate and normalise] --> S[(validated Parquet)]
  V --> Q[(quarantine)]
  S --> L[Load] --> T[(PostgreSQL staging)]
  T --> D[dbt: dimensions, facts, marts] --> B[Superset]
  O[Airflow] -.runs each step.-> N
  N -.state.-> M[(PostgreSQL ops)]
```

| Layer | Responsibility | May change after writing? |
|---|---|---|
| inbox | What a source system delivered | Owned by the source |
| raw | Byte-for-byte copy with checksums | No |
| validated | Typed, normalised records that passed the rules | Rebuilt from raw |
| quarantine | Rejected records with reasons | Rebuilt from raw |
| staging | Validated records in the database, tagged with their delivery | Replaced per delivery |
| warehouse and marts | Dimensional model and business metrics | Rebuilt from staging |

The pipeline is batch. One delivery is the unit of ingestion, retry and lineage.
