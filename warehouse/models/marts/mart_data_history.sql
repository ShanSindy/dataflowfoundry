{{ config(materialized='view') }} -- live: a failed run never reaches the next build
-- Grain: one row per delivery name tried. `first_seen_at` is the pipeline's first attempt, not the
-- time the source wrote the folder, which is not known. `published_at` is when the delivery as now
-- loaded first reached dashboards; reprocessing it moves that time.
{{ delivery_history() }}
