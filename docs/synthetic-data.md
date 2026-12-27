# Synthetic source data

`python -m dataflowfoundry generate --out <folder> --profile small --seed 42 [--defects]`

The generator simulates a retailer one day at a time, from 2026-01-01. The same profile and seed give
identical bytes. Columns are described in [data-dictionary.md](data-dictionary.md).

| Profile | Days | Warehouses | Products | Customers | Base orders per day |
|---|---|---|---|---|---|
| fixture | 14 | 3 | 20 | 40 | 30 |
| small | 60 | 6 | 150 | 2,000 | 80 |
| standard | 150 | 8 | 300 | 15,000 | 400 |
| extended | 365 | 8 | 400 | 40,000 | 600 |

## Behaviour simulated
- Demand varies by region, weekday and season; product popularity is long-tailed.
- Stock is finite. Orders can ship in parts or wait. Stock is replenished by purchase orders:
  each supplier has its own quoted lead time and reliability, later in the busy season.
- Purchase deliveries can be early, late, split, short or over; orders can be cancelled, re-dated or
  redirected to another warehouse; a quantity can be keyed wrongly and corrected; a receipt can stay
  unconfirmed. These are business exceptions, not defects. It does not produce a receipt at another
  warehouse or a line re-dated twice, which hand-written tests cover, or a shipment header naming
  another order, which no committed test covers.
- About 3% of orders are cancelled before shipping.
- One carrier is slower than the others, so some deliveries miss the promised date.
- Returns follow delivery; a few products are returned much more often. Damaged goods are not restocked.
- Prices change, and customers occasionally move region.
- Some delivery confirmations and returns arrive days late.
- A stock snapshot is sent for every warehouse and product every day.

## Defects
`--defects` adds invalid rows (it never changes valid ones) and records each in `_truth/defects.json`.
A correct pipeline therefore produces the same analytical totals with or without defects.

## Assumptions and limits
All values are invented; no relationship to any real business. USD only. No payments, taxes, shipping
charges or exchange rates. No supplier invoices. `--contract 1` generates the earlier sources, with
simple replenishment after 2 to 6 days and no purchase orders. Distributions are plausible, not
calibrated against real data, so patterns found in dashboards are properties of the simulation.
