-- Operational metadata: what arrived, what happened to it and every rejected record.
CREATE TABLE ops.delivery (
    delivery_id      text PRIMARY KEY,
    business_date    date NOT NULL,
    content_sha256   text NOT NULL,
    state            text NOT NULL CHECK (state IN ('loaded', 'failed')),
    failure_class    text,
    failure_detail   text,
    source_rows      bigint NOT NULL DEFAULT 0,
    accepted_rows    bigint NOT NULL DEFAULT 0,
    rejected_rows    bigint NOT NULL DEFAULT 0,
    late_rows        bigint NOT NULL DEFAULT 0,
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (state <> 'loaded' OR source_rows = accepted_rows + rejected_rows)
);

CREATE TABLE ops.delivery_file (
    delivery_id    text NOT NULL REFERENCES ops.delivery ON DELETE CASCADE,
    entity         text NOT NULL,
    sha256         text NOT NULL,
    source_rows    bigint NOT NULL,
    accepted_rows  bigint NOT NULL,
    rejected_rows  bigint NOT NULL,
    PRIMARY KEY (delivery_id, entity),
    CHECK (source_rows = accepted_rows + rejected_rows)
);

CREATE TABLE ops.rejection (
    delivery_id  text NOT NULL REFERENCES ops.delivery ON DELETE CASCADE,
    entity       text NOT NULL,
    line_number  integer NOT NULL,
    rule         text NOT NULL,
    detail       text NOT NULL
);
CREATE INDEX ON ops.rejection (delivery_id);

-- One row per attempt. finished_at stays empty if the process died.
CREATE TABLE ops.run (
    run_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    delivery_id    text NOT NULL,
    started_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz,
    outcome        text CHECK (outcome IN ('loaded', 'already_loaded', 'failed')),
    failure_class  text,
    detail         text
);

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA ops TO dff_ingest;
GRANT SELECT ON ALL TABLES IN SCHEMA ops TO dff_transform;
