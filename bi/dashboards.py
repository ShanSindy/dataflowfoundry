"""What the dashboards contain. Plain data, so it can be checked without Superset.

Money columns are cents in the warehouse; every money metric divides by 100 and says USD.
"""

USD = ",.0f"
COUNT = ",d"
RATE = ".1%"
ONE_DECIMAL = ",.1f"
SCHEME = "dffTeal"
# Teal first on slate. Checked with a colour-vision validator on light and dark surfaces.
COLORS = ["#0d9488", "#c2410c", "#6366f1", "#a16207", "#db2777", "#0284c7", "#65a30d", "#9333ea"]


def metric(label: str, sql: str) -> dict:
    return {"expressionType": "SQL", "sqlExpression": sql, "label": label}


def big(name, dataset, label, sql, number_format, note="", width=3, **extra):
    return {
        "name": name,
        "dataset": dataset,
        "viz": "big_number_total",
        "width": width,
        "params": {
            "metric": metric(label, sql),
            "y_axis_format": number_format,
            "subtitle": note,
            "header_font_size": 0.3,
            "subtitle_font_size": 0.125,
            **extra,
        },
    }


def series(
    name,
    dataset,
    time_column,
    label,
    sql,
    number_format,
    viz="echarts_timeseries_line",
    by=None,
    grain="P1D",
    width=6,
    limit=8,
):
    return {
        "name": name,
        "dataset": dataset,
        "viz": viz,
        "width": width,
        "params": {
            "x_axis": time_column,
            "time_grain_sqla": grain,
            "metrics": [metric(label, sql)],
            "groupby": [by] if by else [],
            "y_axis_format": number_format,
            "y_axis_title": label,
            "y_axis_title_margin": 70,
            "show_legend": bool(by),
            "x_axis_time_format": "%d %b",
            "color_scheme": SCHEME,
            "limit": limit if by else 0,
            "timeseries_limit_metric": metric(label, sql),
            "row_limit": 10000,
        },
    }


def bars(name, dataset, category, label, sql, number_format, width=6, limit=15):
    return {
        "name": name,
        "dataset": dataset,
        "viz": "echarts_timeseries_bar",
        "width": width,
        "params": {
            "x_axis": category,
            "metrics": [metric(label, sql)],
            "groupby": [],
            "orientation": "horizontal",
            "y_axis_format": number_format,
            "x_axis_sort": label,
            "x_axis_sort_asc": True,
            "row_limit": limit,
            "order_desc": True,
            "timeseries_limit_metric": metric(label, sql),
            "show_value": True,
            "time_grain_sqla": None,
            "show_legend": False,
            "color_scheme": SCHEME,
        },
    }


def table(name, dataset, group, metrics, width=12, limit=20, order=None):
    """`metrics` holds (label, SQL, number format); `order` or the first of them sorts."""
    sort = metric(*order) if order else metric(*metrics[0][:2])
    return {
        "name": name,
        "dataset": dataset,
        "viz": "table",
        "width": width,
        "params": {
            "query_mode": "aggregate",
            "groupby": group,
            "metrics": [metric(label, sql) for label, sql, _ in metrics],
            "row_limit": limit,
            "order_desc": True,
            "timeseries_limit_metric": sort,
            "show_cell_bars": False,
            "column_config": {
                label: {"d3NumberFormat": number_format} for label, _, number_format in metrics
            },
        },
    }


NET_SALES = "SUM(net_sales_cents) / 100.0"
ON_TIME = "SUM(orders_due_on_time)::numeric / NULLIF(SUM(orders_due), 0)"
LATE = "SUM(shipments_late)::numeric / NULLIF(SUM(shipments_delivered), 0)"
STOCKOUT = "SUM(products_out_of_stock)::numeric / NULLIF(SUM(products), 0)"
RETURN_RATE = "SUM(returned_units)::numeric / NULLIF(SUM(shipped_units), 0)"
REJECTED = "SUM(rejected_rows)::numeric / NULLIF(SUM(source_rows), 0)"
FRESHNESS = "MAX(latest_business_date)"
# Unconfirmed lines are in neither part: they are shown beside the rate instead.
SUPPLIER_ON_TIME = "SUM(lines_on_time)::numeric / NULLIF(SUM(lines_on_time) + SUM(lines_late), 0)"
FILL_RATE = "SUM(finished_filled)::numeric / NULLIF(SUM(finished_committed), 0)"
FINAL_LEAD = "SUM(final_lead_days)::numeric / NULLIF(SUM(lines_fulfilled), 0)"
AS_DATE = {"time_format": "%Y-%m-%d", "force_timestamp_formatting": True}
AS_TIME = {"time_format": "%Y-%m-%d %H:%M", "force_timestamp_formatting": True}

# Sorts deliveries someone has to look at above the rest, then newest first.
NEEDS_ATTENTION_FIRST = (
    "MAX(CASE WHEN current_status IN ('clean', 'records quarantined', 'name not found',"
    " 'refused, correction loaded', 'withdrawn before loading') THEN 0 ELSE 100000 END"
    " + COALESCE(business_date - DATE '2000-01-01', 0))"
)

DASHBOARDS = [
    {
        "title": "Executive overview",
        "slug": "executive-overview",
        "charts": [
            big(
                "Net sales",
                "mart_daily_sales",
                "Net sales (USD)",
                NET_SALES,
                USD,
                "USD, cancelled orders excluded",
            ),
            big(
                "Net revenue",
                "mart_daily_sales",
                "Net revenue (USD)",
                "SUM(net_revenue_cents) / 100.0",
                USD,
                "USD, after refunds",
            ),
            big(
                "Orders",
                "mart_daily_orders",
                "Orders",
                "SUM(orders)",
                COUNT,
                "not cancelled",
                width=2,
            ),
            big(
                "Average order value",
                "mart_daily_orders",
                "Average order value (USD)",
                "SUM(net_sales_cents) / 100.0 / NULLIF(SUM(orders), 0)",
                ",.2f",
                "USD",
                width=2,
            ),
            big(
                "Data current to",
                "mart_data_freshness",
                "Latest business date",
                FRESHNESS,
                "",
                "last loaded delivery",
                width=2,
                **AS_DATE,
            ),
            series(
                "Net sales by day",
                "mart_daily_sales",
                "sales_date",
                "Net sales (USD)",
                NET_SALES,
                USD,
                width=12,
            ),
            series(
                "Net sales by week and region",
                "mart_daily_sales",
                "sales_date",
                "Net sales (USD)",
                NET_SALES,
                USD,
                by="region_name",
                grain="P1W",
            ),
            bars(
                "Net sales by category",
                "mart_daily_sales",
                "category_name",
                "Net sales (USD)",
                NET_SALES,
                USD,
            ),
        ],
    },
    {
        "title": "Product performance",
        "slug": "product-performance",
        "charts": [
            bars(
                "Top products by net sales",
                "mart_product_monthly",
                "product_name",
                "Net sales (USD)",
                NET_SALES,
                USD,
            ),
            bars(
                "Units sold by category",
                "mart_product_monthly",
                "category_name",
                "Units",
                "SUM(units)",
                COUNT,
            ),
            table(
                "Top 20 return rates (at least 50 shipped units)",
                "mart_product_monthly",
                ["product_name", "category_name"],
                [
                    (
                        "Return rate",
                        f"CASE WHEN SUM(shipped_units) >= 50 THEN {RETURN_RATE} ELSE 0 END",
                        RATE,
                    ),
                    ("Returned units", "SUM(returned_units)", COUNT),
                    ("Shipped units", "SUM(shipped_units)", COUNT),
                ],
            ),
            series(
                "Weekly units, six largest categories",
                "mart_daily_sales",
                "sales_date",
                "Units",
                "SUM(units)",
                COUNT,
                by="category_name",
                grain="P1W",
                width=12,
                limit=6,
            ),
        ],
    },
    {
        "title": "Inventory and warehouses",
        "slug": "inventory",
        "charts": [
            big(
                "Stockout rate",
                "mart_inventory_daily",
                "Stockout rate",
                STOCKOUT,
                RATE,
                "warehouse-product-days ending empty",
                width=6,
            ),
            big(
                "Inventory turnover",
                "mart_inventory_daily",
                "Turnover",
                "SUM(cogs_cents)::numeric / NULLIF(SUM(inventory_value_cents)::numeric"
                " / NULLIF(COUNT(DISTINCT snapshot_date), 0), 0)",
                ",.2f",
                "COGS / average inventory at cost, for the period",
                width=6,
            ),
            series(
                "Stockout rate by day",
                "mart_inventory_daily",
                "snapshot_date",
                "Stockout rate",
                STOCKOUT,
                RATE,
                width=12,
            ),
            series(
                "Units on hand",
                "mart_inventory_daily",
                "snapshot_date",
                "Units",
                "SUM(units_on_hand)",
                COUNT,
                by="warehouse_name",
                width=12,
            ),
            table(
                "Warehouse comparison",
                "mart_inventory_daily",
                ["warehouse_name", "region_name"],
                [
                    ("Stockout rate", STOCKOUT, RATE),
                    ("COGS (USD)", "SUM(cogs_cents) / 100.0", USD),
                    (
                        "Average inventory at cost (USD)",
                        "SUM(inventory_value_cents) / 100.0"
                        " / NULLIF(COUNT(DISTINCT snapshot_date), 0)",
                        USD,
                    ),
                ],
            ),
        ],
    },
    {
        "title": "Fulfillment and logistics",
        "slug": "fulfillment",
        "charts": [
            big(
                "On-time fulfillment",
                "mart_fulfillment_daily",
                "On-time rate",
                ON_TIME,
                RATE,
                "orders due and fully shipped on time",
            ),
            big(
                "Fulfillment hours",
                "mart_fulfillment_daily",
                "Mean hours",
                "SUM(fulfillment_hours_total) / NULLIF(SUM(orders_completed), 0)",
                ",.1f",
                "order to last shipment",
            ),
            big(
                "Shipment delay rate",
                "mart_shipping_daily",
                "Delay rate",
                LATE,
                RATE,
                "delivered after the promised date",
            ),
            big(
                "Overdue shipments",
                "mart_shipping_daily",
                "Overdue",
                "SUM(shipments_overdue)",
                COUNT,
                "not delivered, promised date passed",
            ),
            series(
                "On-time fulfillment by order date",
                "mart_fulfillment_daily",
                "order_date",
                "On-time rate",
                ON_TIME,
                RATE,
            ),
            series(
                "Delay rate by carrier (recent weeks still incomplete)",
                "mart_shipping_daily",
                "shipped_date",
                "Delay rate",
                LATE,
                RATE,
                by="carrier",
                grain="P1W",
            ),
            table(
                "Delivery performance by region and carrier",
                "mart_shipping_daily",
                ["region_name", "carrier"],
                [
                    ("Delay rate", LATE, RATE),
                    ("Delivered", "SUM(shipments_delivered)", COUNT),
                    (
                        "Mean transit hours",
                        "SUM(transit_hours_total) / NULLIF(SUM(shipments_delivered), 0)",
                        ONE_DECIMAL,
                    ),
                ],
            ),
        ],
    },
    {
        "title": "Supplier performance",
        "slug": "supplier-performance",
        "charts": [
            big(
                "Supplier on-time rate",
                "mart_supplier_performance",
                "On-time rate",
                SUPPLIER_ON_TIME,
                RATE,
                "due lines received in full by the first expected date",
            ),
            big(
                "Fill rate",
                "mart_supplier_performance",
                "Fill rate",
                FILL_RATE,
                RATE,
                "finished lines, over-delivery not counted",
            ),
            big(
                "Units outstanding",
                "mart_supplier_performance",
                "Units",
                "SUM(outstanding_quantity)",
                COUNT,
                "on open orders",
                width=2,
            ),
            big(
                "Due lines unconfirmed",
                "mart_supplier_performance",
                "Lines",
                "SUM(lines_unconfirmed)",
                COUNT,
                "left out of the on-time rate",
                width=2,
            ),
            big(
                "Purchasing data current to",
                "mart_supplier_performance",
                "Latest purchasing delivery",
                "MAX(data_through)",
                "",
                "last delivery with purchasing files",
                width=2,
                **AS_DATE,
            ),
            series(
                "On-time rate by first expected month",
                "mart_supplier_performance",
                "expected_month",
                "On-time rate",
                SUPPLIER_ON_TIME,
                RATE,
                grain="P1M",
            ),
            series(
                "Units received by week",
                "mart_receiving_daily",
                "received_date",
                "Units",
                "SUM(units_received)",
                COUNT,
                by="warehouse_name",
                grain="P1W",
            ),
            table(
                "Suppliers",
                "mart_supplier_performance",
                ["supplier_name"],
                [
                    ("On-time rate", SUPPLIER_ON_TIME, RATE),
                    ("Fill rate", FILL_RATE, RATE),
                    ("Days to full receipt", FINAL_LEAD, ONE_DECIMAL),
                    ("Late lines", "SUM(lines_late)", COUNT),
                    (
                        "Partial rate",
                        "SUM(lines_partial)::numeric / NULLIF(SUM(lines_received), 0)",
                        RATE,
                    ),
                    ("Short units", "SUM(short_quantity)", COUNT),
                    ("Over units", "SUM(over_quantity)", COUNT),
                ],
                order=("Order lines", "SUM(order_lines)"),
                limit=100,
            ),
            table(
                "Outstanding purchase order lines, most overdue first",
                "mart_outstanding_purchase_orders",
                ["po_id", "line_number", "supplier_name", "warehouse_name", "product_name"],
                [
                    ("Days overdue", "MAX(days_overdue)", COUNT),
                    ("Units", "SUM(outstanding_quantity)", COUNT),
                    ("Times re-dated", "MAX(expected_revisions)", COUNT),
                ],
                limit=100,
            ),
            bars(
                "Purchasing exceptions",
                "mart_purchasing_exceptions",
                "exception",
                "Cases",
                "COUNT(*)",
                COUNT,
                width=12,
            ),
        ],
    },
    {
        "title": "Data operations",
        "slug": "data-operations",
        "charts": [
            big(
                "Latest business date",
                "mart_data_freshness",
                "Latest business date",
                FRESHNESS,
                "",
                **AS_DATE,
            ),
            big(
                "Rows accepted",
                "mart_data_deliveries",
                "Accepted rows",
                "SUM(accepted_rows)",
                COUNT,
            ),
            big(
                "Rows rejected",
                "mart_data_deliveries",
                "Rejected rows",
                "SUM(rejected_rows)",
                COUNT,
            ),
            big("Rejection rate", "mart_data_deliveries", "Rejection rate", REJECTED, ".3%"),
            bars(
                "Rejections by rule",
                "mart_data_rejections",
                "rule",
                "Rows",
                "SUM(rejected_rows)",
                COUNT,
                width=12,
            ),
            table(
                "Load attempts by outcome",
                "mart_data_runs",
                ["outcome", "failure_class"],
                [
                    ("Attempts", "COUNT(*)", COUNT),
                    ("Mean seconds", "AVG(duration_seconds)", ",.2f"),
                ],
                width=6,
            ),
            table(
                "Warehouse builds and reconciliations",
                "mart_data_steps",
                ["step", "outcome"],
                [("Runs", "COUNT(*)", COUNT), ("Mean seconds", "AVG(duration_seconds)", ",.2f")],
                width=6,
            ),
            table(
                "Deliveries",
                "mart_data_history",
                ["delivery_id", "current_status", "load_result", "source_status"],
                [
                    ("Source rows", "SUM(source_rows)", COUNT),
                    ("Quarantined rows", "SUM(rejected_rows)", COUNT),
                    ("Late rows", "SUM(late_rows)", COUNT),
                ],
                width=12,
                limit=500,
                order=("Attention", NEEDS_ATTENTION_FIRST),
            ),
            big(
                "Published business date",
                "mart_data_status",
                "Published business date",
                "MAX(published_business_date)",
                "",
                **AS_DATE,
            ),
            big(
                "Deliveries awaiting publication",
                "mart_data_status",
                "Awaiting publication",
                "SUM(deliveries_awaiting_publication)",
                COUNT,
            ),
            big(
                "Unresolved refusals",
                "mart_data_status",
                "Unresolved refusals",
                "SUM(unresolved_refusals)",
                COUNT,
            ),
            big(
                "Source problems",
                "mart_data_status",
                "Source problems",
                "SUM(source_problems)",
                COUNT,
            ),
            table(
                "Publication and validation",
                "mart_data_status",
                [
                    "last_publication_state",
                    "last_publication_id",
                    "last_published_at",
                    "last_validated_publication_id",
                    "last_build_result",
                    "last_build_id",
                    "last_build_at",
                ],
                [("Days since newest data", "MAX(days_since_published_business_date)", COUNT)],
                width=12,
                limit=10,
            ),
            table(
                "Source freshness",
                "mart_data_sources",
                ["entity", "last_business_date", "last_loaded_at"],
                [("Days behind newest", "MAX(days_behind)", COUNT)],
                width=12,
                limit=50,
            ),
            table(
                "Delivery history",
                "mart_data_history",
                [
                    "delivery_id",
                    "current_status",
                    "first_seen_at",
                    "processed_at",
                    "published_at",
                    "publication_id",
                    "source_checked_at",
                    "correction_delivery_id",
                    "arrived_late",
                    "last_run_id",
                ],
                [("Attempts", "SUM(attempts)", COUNT)],
                width=12,
                limit=500,
                order=("Newest", "MAX(business_date)"),
            ),
        ],
    },
]


def chart_sql(chart: dict) -> str:
    """The aggregate a chart asks for, as plain SQL, used to test definitions without Superset.

    Identifiers and expressions come only from this file.
    """
    params = chart["params"]
    group = [*params.get("groupby", [])]
    if "x_axis" in params:
        group.insert(0, params["x_axis"])
    metrics = params.get("metrics") or [params["metric"]]
    columns = group + [f'{m["sqlExpression"]} AS "{m["label"]}"' for m in metrics]
    sql = f"SELECT {', '.join(columns)} FROM marts.{chart['dataset']}"  # noqa: S608
    if group:
        sql += f" GROUP BY {', '.join(group)}"
    return sql


COLUMN_LABELS = {
    "product_name": "Product",
    "category_name": "Category",
    "warehouse_name": "Warehouse",
    "region_name": "Region",
    "carrier": "Carrier",
    "outcome": "Outcome",
    "failure_class": "Failure class",
    "step": "Step",
    "delivery_id": "Delivery",
    "state": "State",
    "rule": "Rule",
    "supplier_name": "Supplier",
    "po_id": "Purchase order",
    "line_number": "Line",
    "exception": "Exception",
    "entity": "Source",
    "last_business_date": "Last business date",
    "last_loaded_at": "Last loaded",
    "current_status": "Status",
    "load_result": "Load result",
    "source_status": "Source",
    "source_checked_at": "Source checked",
    "correction_delivery_id": "Corrected by",
    "arrived_late": "Arrived late",
    "last_publication_state": "Publication state",
    "last_publication_id": "Publication",
    "last_published_at": "Published",
    "last_validated_publication_id": "Last validated",
    "last_build_result": "Last build",
    "last_build_id": "Build",
    "last_build_at": "Built",
    "first_seen_at": "First seen",
    "processed_at": "Processed",
    "published_at": "Published",
    "publication_id": "Publication",
    "publication_reconciled": "Reconciled",
    "last_run_id": "Last run",
}


def rows(charts: list) -> list[list]:
    """Pack charts, in order, into dashboard rows of twelve columns."""
    packed: list[list] = []
    used = 12
    for chart in charts:
        if used + chart["width"] > 12:
            packed.append([])
            used = 0
        packed[-1].append(chart)
        used += chart["width"]
    return packed
