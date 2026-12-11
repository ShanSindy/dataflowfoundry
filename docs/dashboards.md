# Dashboards

Five Apache Superset dashboards over the `marts` schema. Superset connects as `dff_bi`, which can
only read, and the connection has DML disabled.

```sh
docker compose --profile bi up -d --wait superset   # http://127.0.0.1:8188
```

Sign in as `admin` with the password in `secrets/superset_admin_password`.

## Configuration is code

[`bi/dashboards.py`](../bi/dashboards.py) defines every chart; [`bi/provision.py`](../bi/provision.py)
creates the connection, datasets, charts, layout and filters. `superset-init` runs it on every start,
and repeating it updates in place. Edits made in the browser to a provisioned chart are overwritten.

Setup reads the mart columns, so `warehouse-init` first builds any warehouse model that does not
exist yet. On a new deployment the dashboards are therefore present but empty until the first
pipeline run. It never rebuilds a model that already exists.

The data operations marts for deliveries, rejections, load attempts and build history are views, so
that dashboard shows a failed load immediately, not after the next successful build.

The tests run each chart's aggregate as `dff_bi` against a generated warehouse, so a renamed column
or a metric that stops returning data fails CI. The CI smoke job also starts Superset from empty
volumes and checks that every dashboard and chart is provisioned; it does not render them.

| Dashboard | Shows | Filters |
|---|---|---|
| Executive overview | Net sales and revenue, orders, average order value, freshness, trends | Date, region |
| Product performance | Top products, units by category, return rates, weekly demand | Date |
| Inventory and warehouses | Stockout rate, turnover, units on hand, warehouse comparison | Date |
| Fulfillment and logistics | On-time rate, fulfillment time, delay rate by carrier and region | Date, region |
| Data operations | Freshness, accepted and rejected rows, rejection rules, load and build history | Date |

Metric definitions are in [metrics.md](metrics.md). Money is shown in US dollars; the warehouse
stores integer cents.

![Executive overview](images/executive-overview.png)
![Product performance](images/product-performance.png)
![Inventory and warehouses](images/inventory.png)
![Fulfillment and logistics](images/fulfillment.png)
![Data operations](images/data-operations.png)

The screenshots use the `standard` profile with seed 42 and injected defects. All data is synthetic.

## How the values were checked

On that dataset, ten headline values (net sales, net revenue, orders, average order value, stockout
rate, turnover, on-time rate, fulfillment hours, delay rate, overdue shipments) were recomputed from
the fact tables without the marts and matched what the browser displayed. With the region filter set
to Central, net sales, net revenue, orders and average order value matched as well, and with the date
filter set to May 2026 net sales, orders, on-time rate and stockout rate matched the marts. Dark mode
was checked in the browser.

## Reading the charts

- **The latest weeks of delay rate fall sharply.** Delay rate is late deliveries over delivered
  shipments. Recent shipments that will be late have not been delivered yet, so they are missing from
  both sides. Judge carriers on complete weeks.
- **The first and last weekly points cover partial weeks.**
- **Stockout rate starts near zero.** The generator opens every warehouse with stock; the first
  weeks show it running down, not an operational improvement.
- The return-rate table keeps the top 20, so Superset marks it with a row-limit warning icon.
