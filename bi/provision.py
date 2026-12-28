"""Create (or update) the admin user, the read-only connection, datasets, charts and dashboards.

Run inside the Superset image after `superset db upgrade` and `superset init`. Safe to repeat.
"""

import json
from pathlib import Path

from dashboards import COLUMN_LABELS, DASHBOARDS, SCHEME, rows
from superset.app import create_app

DATABASE = "DataFlowFoundry marts"
DATE_COLUMN = {
    "mart_daily_sales": "sales_date",
    "mart_daily_orders": "order_date",
    "mart_product_monthly": "order_month",
    "mart_inventory_daily": "snapshot_date",
    "mart_fulfillment_daily": "order_date",
    "mart_shipping_daily": "shipped_date",
    "mart_supplier_performance": "expected_month",
    "mart_outstanding_purchase_orders": "original_expected_date",
    "mart_receiving_daily": "received_date",
    "mart_purchasing_exceptions": "event_date",
    "mart_data_deliveries": "business_date",
    "mart_data_runs": "started_at",
    "mart_data_steps": "started_at",
    "mart_data_rejections": None,
    "mart_data_freshness": None,
    "mart_data_status": None,
    "mart_data_history": "business_date",
    "mart_data_sources": None,  # a date range must not hide a stale source
}


def secret(name: str) -> str:
    return Path(f"/run/secrets/{name}").read_text().strip()


def layout(title: str, charts: list) -> str:
    position = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
        "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
        "HEADER_ID": {"type": "HEADER", "id": "HEADER_ID", "meta": {"text": title}},
    }
    chart_of = {spec["name"]: chart for spec, chart in charts}
    for number, row in enumerate(rows([spec for spec, _ in charts])):
        row_id = f"ROW-{number}"
        position["GRID_ID"]["children"].append(row_id)
        position[row_id] = {
            "type": "ROW",
            "id": row_id,
            "children": [],
            "parents": ["ROOT_ID", "GRID_ID"],
            "meta": {"background": "BACKGROUND_TRANSPARENT"},
        }
        for spec in row:
            chart = chart_of[spec["name"]]
            key = f"CHART-{chart.id}"
            position[row_id]["children"].append(key)
            height = 30 if spec["viz"] == "big_number_total" else 60
            position[key] = {
                "type": "CHART",
                "id": key,
                "children": [],
                "parents": ["ROOT_ID", "GRID_ID", row_id],
                "meta": {
                    "chartId": chart.id,
                    "width": spec["width"],
                    "height": height,
                    "sliceName": chart.slice_name,
                    "uuid": str(chart.uuid),
                    "sliceNameOverride": spec["name"],
                },
            }
    return json.dumps(position)


def date_filter() -> dict:
    return {
        "id": "NATIVE_FILTER-date",
        "name": "Date range",
        "filterType": "filter_time",
        "type": "NATIVE_FILTER",
        "targets": [{}],
        "cascadeParentIds": [],
        "defaultDataMask": {"filterState": {}},
        "controlValues": {},
        "scope": {"rootPath": ["ROOT_ID"], "excluded": []},
    }


def name_filter(column: str, label: str, dataset_id: int) -> dict:
    return {
        "id": f"NATIVE_FILTER-{column}",
        "name": label,
        "filterType": "filter_select",
        "type": "NATIVE_FILTER",
        "cascadeParentIds": [],
        "targets": [{"datasetId": dataset_id, "column": {"name": column}}],
        "defaultDataMask": {"filterState": {}},
        "controlValues": {"multiSelect": True, "enableEmptyFilter": False},
        "scope": {"rootPath": ["ROOT_ID"], "excluded": []},
    }


def main() -> None:
    app = create_app()
    with app.app_context():
        from superset import db, security_manager
        from superset.connectors.sqla.models import SqlaTable
        from superset.models.core import Database
        from superset.models.dashboard import Dashboard
        from superset.models.slice import Slice

        if not security_manager.find_user("admin"):
            security_manager.add_user(
                "admin",
                "Local",
                "Admin",
                "admin@localhost.invalid",
                security_manager.find_role("Admin"),
                password=secret("superset_admin_password"),
            )

        database = db.session.query(Database).filter_by(database_name=DATABASE).one_or_none()
        if database is None:
            database = Database(database_name=DATABASE)
            db.session.add(database)
        database.set_sqlalchemy_uri(
            f"postgresql+psycopg2://dff_bi:{secret('db_bi_password')}@db:5432/dff"
        )
        database.expose_in_sqllab = True  # read only: the role cannot write
        database.allow_dml = False
        db.session.flush()

        datasets = {}
        for table_name, date_column in DATE_COLUMN.items():
            dataset = (
                db.session.query(SqlaTable)
                .filter_by(table_name=table_name, schema="marts", database_id=database.id)
                .one_or_none()
            )
            if dataset is None:
                dataset = SqlaTable(table_name=table_name, schema="marts", database=database)
                db.session.add(dataset)
                db.session.flush()
            dataset.fetch_metadata()
            dataset.main_dttm_col = date_column
            for column in dataset.columns:
                column.verbose_name = COLUMN_LABELS.get(column.column_name)
            datasets[table_name] = dataset
        db.session.flush()

        for spec in DASHBOARDS:
            placed = []
            for chart_spec in spec["charts"]:
                dataset = datasets[chart_spec["dataset"]]
                name = f"{spec['title']}: {chart_spec['name']}"
                chart = db.session.query(Slice).filter_by(slice_name=name).one_or_none()
                if chart is None:
                    chart = Slice(slice_name=name)
                    db.session.add(chart)
                params = dict(
                    chart_spec["params"],
                    viz_type=chart_spec["viz"],
                    datasource=f"{dataset.id}__table",
                    adhoc_filters=[],
                    time_range="No filter",
                    granularity_sqla=DATE_COLUMN[chart_spec["dataset"]],
                )
                chart.viz_type = chart_spec["viz"]
                chart.datasource_type = "table"
                chart.datasource_id = dataset.id
                chart.params = json.dumps(params)
                db.session.flush()
                placed.append((chart_spec, chart))

            dashboard = db.session.query(Dashboard).filter_by(slug=spec["slug"]).one_or_none()
            if dashboard is None:
                dashboard = Dashboard(slug=spec["slug"])
                db.session.add(dashboard)
            dashboard.dashboard_title = spec["title"]
            dashboard.published = True
            dashboard.slices = [chart for _, chart in placed]
            dashboard.position_json = layout(spec["title"], placed)
            filters = [date_filter()]
            if spec["slug"] in ("executive-overview", "fulfillment"):
                source = (
                    "mart_daily_sales"
                    if spec["slug"] == "executive-overview"
                    else "mart_shipping_daily"
                )
                filters.append(name_filter("region_name", "Region", datasets[source].id))
            if spec["slug"] == "supplier-performance":
                performance = datasets["mart_supplier_performance"].id
                filters.append(name_filter("supplier_name", "Supplier", performance))
                filters.append(name_filter("warehouse_name", "Warehouse", performance))
            dashboard.json_metadata = json.dumps(
                {"native_filter_configuration": filters, "color_scheme": SCHEME}
            )
        wanted = {f"{d['title']}: {c['name']}" for d in DASHBOARDS for c in d["charts"]}
        for dataset in datasets.values():
            for chart in db.session.query(Slice).filter_by(datasource_id=dataset.id).all():
                if chart.slice_name not in wanted and chart.slice_name.startswith(
                    tuple(f"{d['title']}: " for d in DASHBOARDS)
                ):
                    db.session.delete(chart)
        db.session.commit()
        print(f"provisioned {len(DASHBOARDS)} dashboards")


if __name__ == "__main__":
    main()
