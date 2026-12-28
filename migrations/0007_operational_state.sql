-- What the inbox looked like each time it was checked, apart from what was loaded from it. A row is
-- one period in one state: it is extended while nothing changes and never removed.
CREATE TABLE ops.source_state (
    observation_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    delivery_id      text NOT NULL,
    state            text NOT NULL CHECK (state IN ('intact', 'missing', 'invalid', 'changed')),
    failure_class    text,
    detail           text,
    first_seen_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_checked_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ON ops.source_state (delivery_id, observation_id);
GRANT SELECT, INSERT, UPDATE (last_checked_at) ON ops.source_state TO dff_ingest;
GRANT SELECT ON ops.source_state TO dff_transform;

-- What a build or check concluded, and about which publication.
ALTER TABLE ops.step
    ADD COLUMN publication_id bigint,
    ADD COLUMN result text CHECK (
        result IN ('published', 'held back', 'build error', 'passed', 'failed', 'check error')
    );
