# Architecture

```mermaid
flowchart LR
  G[Source generator] --> I[(inbox: one folder per delivery)]
  I --> N[Ingest: verify manifest, store] --> R[(raw: immutable copies)]
  R --> V[Validate and normalise] --> S[(validated Parquet)]
  V --> Q[(quarantine)]
  S --> L[Load] --> T[(PostgreSQL staging)]
  T --> D[dbt: candidates in warehouse schema] --> C{data tests and reconciliation}
  C -- pass, one transaction --> P[(marts)] --> B[Superset]
  C -- fail --> K[marts unchanged]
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
| warehouse | Current-version views, and candidates not yet published | Rebuilt by each build |
| marts | Published dimensional model and business metrics | Replaced only by a build that passed its checks |

The pipeline is batch. One delivery is the unit of ingestion, retry and lineage.

## Lineage

Which tables feed each dashboard. Arrows follow the data.

```mermaid
flowchart LR
  subgraph staging
    o[orders, order_items]
    s[shipments, shipment_items]
    r[returns]
    i[inventory movements and snapshots]
    d[customers, products, warehouses, regions, categories]
  end
  subgraph facts
    ol[fct_order_line]
    of[fct_order_fulfillment]
    sh[fct_shipment]
    re[fct_return]
    inv[fct_inventory_snapshot, fct_inventory_movement]
  end
  o --> ol & of
  s --> ol & of & sh
  r --> ol & re
  i --> inv
  d --> facts
  ol --> sales[mart_daily_sales, mart_daily_orders, mart_product_monthly]
  re --> sales
  of --> ful[mart_fulfillment_daily]
  sh --> shp[mart_shipping_daily]
  inv --> stock[mart_inventory_daily]
  ol --> stock
  sh --> stock
  ops[(ops: deliveries, runs, rejections, steps)] --> data[mart_data_*]
  sales --> EX[Executive overview] & PP[Product performance]
  ful --> FL[Fulfillment and logistics]
  shp --> FL
  stock --> IW[Inventory and warehouses]
  data --> DO[Data operations]
  data --> EX
```

Every staging row carries its `delivery_id` and source line number, so a warehouse value can be
traced back to the line of the file that supplied it.

## Running services

```mermaid
flowchart LR
  browser([Browser on this machine]) -->|127.0.0.1:8188 and 8189| gw[gateway]
  gw -- web network --> sup[superset]
  gw -- web network --> api[airflow api]
  sched[airflow scheduler and dag processor] -- data network --> db[(PostgreSQL)]
  sup -- data network, read only --> db
  api -- data network --> db
  sched --- vol[(data volume)]
```

Only the gateway has a route out ([decision 0003](decisions/0003-network-isolation.md)).
