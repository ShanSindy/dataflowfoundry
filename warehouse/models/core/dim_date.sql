with bounds as (
    select min(snapshot_date) as first_day, max(snapshot_date) as last_day
    from {{ ref('stg_inventory_snapshots') }}
    union all
    select min((ordered_at at time zone 'UTC')::date), max(promised_ship_date)
    from {{ ref('stg_orders') }}
)

select
    day::date as date_day,
    extract(isoyear from day)::int as iso_year,
    extract(week from day)::int as iso_week,
    date_trunc('month', day)::date as month_start,
    extract(isodow from day)::int as iso_weekday
from generate_series(
    (select min(first_day) from bounds)::timestamp,
    (select max(last_day) from bounds)::timestamp,
    interval '1 day'
) as day
