-- History of warehouse builds and reconciliations (ingest attempts are in ops.run).
CREATE TABLE ops.step (
    step_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    step         text NOT NULL CHECK (step IN ('transform', 'reconcile')),
    started_at   timestamptz NOT NULL,
    finished_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    outcome      text NOT NULL CHECK (outcome IN ('ok', 'failed')),
    detail       text
);
GRANT SELECT, INSERT ON ops.step TO dff_ingest;
GRANT SELECT ON ops.step TO dff_transform;
