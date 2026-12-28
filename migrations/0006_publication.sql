-- One row per publication, written in the transaction that makes the build visible: what the
-- dashboards started showing, and when.
CREATE TABLE ops.publication (
    publication_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    published_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_load_seq         bigint NOT NULL,
    latest_business_date  date,
    reconciled            boolean NOT NULL
);
GRANT SELECT, INSERT ON ops.publication TO dff_transform;
