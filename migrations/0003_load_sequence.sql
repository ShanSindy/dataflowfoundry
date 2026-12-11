-- Order in which deliveries committed. Loads are serialised by an advisory lock and the row is
-- written inside it, so a higher number was always committed later. Incremental models use this.
ALTER TABLE ops.delivery ADD COLUMN load_seq bigint GENERATED ALWAYS AS IDENTITY;
CREATE INDEX ON ops.delivery (load_seq);
