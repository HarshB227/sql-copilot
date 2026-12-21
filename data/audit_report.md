# Data audit report

| check | value |
|---|---|
| total_rows | 1067371 |
| exact_duplicate_rows | 34335 |
| null_customer_id | 243007 |
| null_description | 4382 |
| cancellation_rows | 19494 |
| cancellation_positive_qty | 1 |
| noncancel_nonpositive_qty | 3457 |
| nonpositive_price_rows | 6207 |
| non_product_rows | 6093 |
| distinct_invoices | 53628 |
| distinct_customers | 5942 |
| distinct_stock_codes | 5304 |
| invoices_multi_customer | 0 |
| invoices_multi_country | 0 |
| invoices_multi_date | 83 |
| stock_codes_multi_description | 1232 |
| min_invoice_date | 2009-12-01 07:45:00 |
| max_invoice_date | 2011-12-09 12:50:00 |

## Most frequent non-product stock codes

| stock_code | rows |
|---|---|
| POST | 2122 |
| DOT | 1446 |
| M | 1421 |
| C2 | 282 |
| D | 177 |
| S | 104 |
| BANK CHARGES | 102 |
| ADJUST | 67 |
| AMAZONFEE | 43 |
| DCGS0058 | 31 |
| gift_0001_20 | 29 |
| gift_0001_30 | 29 |
| DCGSSGIRL | 25 |
| DCGSSBOY | 23 |
| PADS | 19 |

## After cleaning

Produced by `db/transform.sql` on the full dataset (raw rows: 1,067,371).

| measure | value |
|---|---|
| invoice lines kept (`core.fact_invoice_line`) | 1,021,128 |
| net revenue (cancellations as negatives) | 18,926,266.18 |
| gross revenue (positive lines only) | 19,642,692.15 |
| invoices (including cancellations) | 46,921 |
| orders (non-cancellation invoices) | 39,516 |
| customers (`core.dim_customer`) | 5,875 |
| products (`core.dim_product`) | 4,891 |

Invoice-level checks on real data: 0 invoices with more than one customer, 0 with more than one country, 0 with a mix of blank and real customer IDs. 83 invoices have lines time-stamped up to 9 minutes apart (none across a day boundary); `invoice_date` is the earliest timestamp.
