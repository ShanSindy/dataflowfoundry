-- Generated from contracts.py (staging_ddl). One row per delivered record version.

CREATE TABLE staging.purchase_orders (
    po_id text NOT NULL,
    supplier_id text NOT NULL,
    warehouse_id text NOT NULL,
    ordered_at timestamptz NOT NULL,
    status text NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (po_id, updated_at)
);
CREATE INDEX ON staging.purchase_orders (delivery_id);

CREATE TABLE staging.purchase_order_lines (
    po_id text NOT NULL,
    line_number integer NOT NULL,
    product_id text NOT NULL,
    ordered_quantity integer NOT NULL,
    cancelled_quantity integer NOT NULL,
    expected_date date NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (po_id, line_number, updated_at)
);
CREATE INDEX ON staging.purchase_order_lines (delivery_id);

CREATE TABLE staging.inbound_shipments (
    inbound_id text NOT NULL,
    po_id text NOT NULL,
    warehouse_id text NOT NULL,
    dispatched_at timestamptz NOT NULL,
    received_at timestamptz,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (inbound_id, updated_at)
);
CREATE INDEX ON staging.inbound_shipments (delivery_id);

CREATE TABLE staging.inbound_shipment_items (
    inbound_id text NOT NULL,
    po_id text NOT NULL,
    line_number integer NOT NULL,
    quantity integer NOT NULL,
    updated_at timestamptz NOT NULL,
    delivery_id text NOT NULL,
    source_line integer NOT NULL,
    PRIMARY KEY (inbound_id, line_number, updated_at)
);
CREATE INDEX ON staging.inbound_shipment_items (delivery_id);

GRANT SELECT, INSERT, DELETE ON staging.purchase_orders, staging.purchase_order_lines, staging.inbound_shipments, staging.inbound_shipment_items TO dff_ingest;
GRANT SELECT ON staging.purchase_orders, staging.purchase_order_lines, staging.inbound_shipments, staging.inbound_shipment_items TO dff_transform;
