-- Generated from contracts.py (staging_ddl). One row per delivered record version.

CREATE TABLE staging.regions (
    region_id text NOT NULL,
    region_name text NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (region_id, updated_at)
);
CREATE INDEX ON staging.regions (delivery_id);

CREATE TABLE staging.warehouses (
    warehouse_id text NOT NULL,
    warehouse_name text NOT NULL,
    region_id text NOT NULL,
    opened_on date NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (warehouse_id, updated_at)
);
CREATE INDEX ON staging.warehouses (delivery_id);

CREATE TABLE staging.suppliers (
    supplier_id text NOT NULL,
    supplier_name text NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (supplier_id, updated_at)
);
CREATE INDEX ON staging.suppliers (delivery_id);

CREATE TABLE staging.categories (
    category_id text NOT NULL,
    category_name text NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (category_id, updated_at)
);
CREATE INDEX ON staging.categories (delivery_id);

CREATE TABLE staging.products (
    product_id text NOT NULL,
    sku text NOT NULL,
    product_name text NOT NULL,
    category_id text NOT NULL,
    supplier_id text NOT NULL,
    list_price_cents bigint NOT NULL,
    unit_cost_cents bigint NOT NULL,
    currency text NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (product_id, updated_at)
);
CREATE INDEX ON staging.products (delivery_id);

CREATE TABLE staging.customers (
    customer_id text NOT NULL,
    customer_label text NOT NULL,
    region_id text NOT NULL,
    segment text NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (customer_id, updated_at)
);
CREATE INDEX ON staging.customers (delivery_id);

CREATE TABLE staging.orders (
    order_id text NOT NULL,
    customer_id text NOT NULL,
    warehouse_id text NOT NULL,
    ordered_at timestamptz NOT NULL,
    promised_ship_date date NOT NULL,
    status text NOT NULL,
    currency text NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (order_id, updated_at)
);
CREATE INDEX ON staging.orders (delivery_id);

CREATE TABLE staging.order_items (
    order_id text NOT NULL,
    line_number integer NOT NULL,
    product_id text NOT NULL,
    quantity integer NOT NULL,
    unit_price_cents bigint NOT NULL,
    discount_amount_cents bigint NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (order_id, line_number, updated_at)
);
CREATE INDEX ON staging.order_items (delivery_id);

CREATE TABLE staging.shipments (
    shipment_id text NOT NULL,
    order_id text NOT NULL,
    warehouse_id text NOT NULL,
    carrier text NOT NULL,
    shipped_at timestamptz NOT NULL,
    promised_delivery_date date NOT NULL,
    delivered_at timestamptz,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (shipment_id, updated_at)
);
CREATE INDEX ON staging.shipments (delivery_id);

CREATE TABLE staging.shipment_items (
    shipment_id text NOT NULL,
    order_id text NOT NULL,
    line_number integer NOT NULL,
    quantity integer NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (shipment_id, line_number, updated_at)
);
CREATE INDEX ON staging.shipment_items (delivery_id);

CREATE TABLE staging.returns (
    return_id text NOT NULL,
    order_id text NOT NULL,
    line_number integer NOT NULL,
    quantity integer NOT NULL,
    refund_amount_cents bigint NOT NULL,
    reason text NOT NULL,
    returned_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (return_id, updated_at)
);
CREATE INDEX ON staging.returns (delivery_id);

CREATE TABLE staging.inventory_movements (
    movement_id text NOT NULL,
    warehouse_id text NOT NULL,
    product_id text NOT NULL,
    movement_type text NOT NULL,
    quantity integer NOT NULL,
    occurred_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (movement_id, updated_at)
);
CREATE INDEX ON staging.inventory_movements (delivery_id);

CREATE TABLE staging.inventory_snapshots (
    snapshot_date date NOT NULL,
    warehouse_id text NOT NULL,
    product_id text NOT NULL,
    on_hand integer NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (snapshot_date, warehouse_id, product_id, updated_at)
);
CREATE INDEX ON staging.inventory_snapshots (delivery_id);

GRANT SELECT, INSERT, DELETE ON ALL TABLES IN SCHEMA staging TO dff_ingest;
GRANT SELECT ON ALL TABLES IN SCHEMA staging TO dff_transform;
