# Metric definitions

All dates are UTC. Money is stored in cents, USD. A zero denominator gives no value, not zero.
"Cancelled" means the current order status is cancelled.

| Metric | Definition | Date basis | Source |
|---|---|---|---|
| Gross sales | sum(quantity x unit price), cancelled excluded | order date | mart_daily_sales |
| Discounts | sum(line discount), cancelled excluded | order date | mart_daily_sales |
| Net sales | gross sales - discounts | order date | mart_daily_sales |
| Refunds | sum(refund amount) | return date | mart_daily_sales |
| Net revenue | net sales - refunds | each on its own date | mart_daily_sales |
| Orders | distinct non-cancelled orders | order date | mart_daily_orders |
| Units sold | ordered units, cancelled excluded (shipped or not) | order date | mart_daily_sales |
| Average order value | net sales / orders | order date | mart_daily_orders |
| Return rate | returned units / shipped units, by order month | order month | mart_product_monthly |
| Fulfilment duration | mean hours from order to the last shipment, fully shipped orders only | order date | mart_fulfillment_daily |
| On-time fulfilment | orders fully shipped by the promised date / orders whose promised date has been reported | order date | mart_fulfillment_daily |
| Shipment delay rate | delivered after the promised date / delivered shipments | shipped date | mart_shipping_daily |
| Overdue shipments | not delivered and promised date passed | shipped date | mart_shipping_daily |
| Stockout rate | warehouse-product-days ending with zero stock / all warehouse-product-days | snapshot date | mart_inventory_daily |
| Availability | 1 - stockout rate | snapshot date | mart_inventory_daily |
| Inventory turnover | COGS in the period / average daily inventory value at cost | shipped date, snapshot date | mart_inventory_daily |
| Data freshness | latest business date loaded and when | load | mart_data_freshness |
| Load success rate | loaded / finished load attempts (finding nothing new is not an attempt) | run | mart_data_runs |
| Rejection rate | rejected rows / source rows | delivery | mart_data_deliveries |

Supplier and purchasing measures are defined in [procurement.md](procurement.md#measures).

COGS is shipped units times the product cost in force when the order was placed.

## Limitations
- Return rate for recent months is understated: those orders can still be returned.
- On-time fulfilment counts an order as due once data for its promised date has arrived.
- Shipment delay rate ignores shipments not yet delivered; read it with overdue shipments.
- Stockout rate is an end-of-day measure; a shortage filled the same day is not seen.
- Turnover is for the period chosen and is not annualised. It ignores damaged returns and shrinkage
  in COGS. Over a short period it is sensitive to the opening stock level.
- Return reasons and carriers are properties of the simulation, not findings about a real business.
