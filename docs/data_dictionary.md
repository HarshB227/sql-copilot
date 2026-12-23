# Data dictionary

## 1. Source

- Dataset: Online Retail II (UCI Machine Learning Repository), transactions of a UK online gift retailer.
- Date range: 2009-12-01 07:45:00 to 2011-12-09 12:50:00.
- Raw rows: 1,067,371 (table `raw_retail`).

## 2. Tables and columns

The assistant can only query the four views in the `analytics` schema. Only `fact_invoice_line` holds amounts.

**analytics.dim_product** (one row per product, 4,891 rows)

| column | type | meaning |
|---|---|---|
| stock_code | text | Product code, five digits with an optional suffix |
| description | text | Product name (the most frequent description for that code) |

**analytics.dim_customer** (one row per customer, 5,875 rows)

| column | type | meaning |
|---|---|---|
| customer_id | text | Customer identifier |
| country | text | Country of the customer's earliest invoice |
| first_purchase_date | date | Date of the customer's first non-cancellation invoice. NULL for the 23 customers whose only invoices are cancellations |

Customers with only cancellation invoices stay in this table (country is still the country of their earliest invoice). Of all 5,875 customers, 209 have a cancellation as their earliest invoice; 186 of those later bought something, so their first purchase date is later than their first invoice.

**analytics.fact_invoice** (one row per invoice, 46,921 rows, no amounts)

| column | type | meaning |
|---|---|---|
| invoice_no | text | Invoice number. Cancellations start with "C" |
| invoice_date | timestamp without time zone | Invoice date and time (earliest line timestamp) |
| customer_id | text | Customer, NULL when the invoice has no customer ID |
| country | text | Country the invoice was shipped to |
| is_cancellation | boolean | True for cancellation (return) invoices |

**analytics.fact_invoice_line** (one row per invoice line, 1,021,128 rows, the only table with amounts)

| column | type | meaning |
|---|---|---|
| line_id | bigint | Line identifier |
| invoice_no | text | Invoice this line belongs to |
| stock_code | text | Product sold |
| quantity | integer | Units. Negative on cancellations |
| unit_price | numeric(12,4) | Price per unit |
| line_amount | numeric(16,4) | quantity x unit_price. Negative on cancellations |

## 3. Business definitions

These mirror `docs/definitions.yaml`.

- **Revenue (default, "net revenue"):** sum of line amounts over cleaned product lines, with cancellations included as negative amounts. This is the meaning of "revenue" and "sales" unless the question says otherwise.
- **Gross revenue:** sum of positive line amounts only, before cancellations. Used only when the question says gross or before returns.
- **Orders:** number of distinct non-cancellation invoices.
- **Value of cancellations:** SUM(line_amount) over cancellation invoices, reported negative as stored. Returned units (only when asked for units or items returned) are reported as a positive number, -SUM(quantity).
- **Unique customers:** number of distinct non-null customer IDs. Rows without a customer ID count toward revenue but not toward customer metrics.
- **Date field:** `fact_invoice.invoice_date`.
- **Region:** "region" means country.
- **As-of date:** relative periods are measured from 2011-12-09, the last day in the data, not from today.
  - last month: the calendar month before the month containing the as-of date.
  - last N days: the N days ending on the as-of date, including the as-of date.
  - this year: January 1 of the as-of year through the as-of date.

## 4. Cleaning rules and impact

Rules are applied in this order. Each count is for rows left over from the previous rule.

| step | rule | rows removed |
|---|---|---|
| | Raw rows | 1,067,371 |
| 1 | Remove exact duplicate rows | 34,335 |
| 2 | Remove non-product stock codes (code does not start with five digits) | 5,980 |
| 3 | Remove rows with unit price of zero or less | 5,928 |
| 4 | Remove rows with the wrong sign (a cancellation with quantity of zero or more, or a normal invoice with quantity of zero or less) | 0 |
| | **Invoice lines kept** | **1,021,128** |

Step 4 removes nothing because the rows with a wrong sign were already removed by the earlier steps. The audit counts each problem on the raw data separately (6,093 non-product rows, 6,207 rows with price of zero or less), so those figures overlap and are larger than the step counts above.

After cleaning: net revenue 18,926,266.18, gross revenue 19,642,692.15, 46,921 invoices, 39,516 orders, 5,875 customers, 4,891 products.

## 5. Known data quirks

- **Missing customer ID:** 243,007 of 1,067,371 raw rows (22.8%) have no customer ID. They count toward revenue but not toward customer counts.
- **Cancellations:** 19,494 raw rows are on cancellation invoices (invoice number starts with "C"). In the cleaned data, 7,405 of the 46,921 invoices are cancellations.
- **Stock codes with several descriptions:** 1,232 stock codes appear with more than one description. The product table keeps the most frequent description for each code.
- **Invoice consistency:** no invoice has more than one customer or more than one country. 83 invoices have lines time-stamped up to 9 minutes apart (none across a day boundary); the invoice date is the earliest timestamp.
- **Units sold:** `units_sold` is the sum of `quantity` on non-cancellation invoice lines (`NOT is_cancellation`); returned units are not subtracted. This is deliberate and consistent with the dev reference queries.
- **Customer metrics:** `unique_customers` counts distinct customer IDs on any invoice (including cancellation-only customers). `ordering_customers` counts distinct customer IDs with at least one non-cancellation invoice and is the meaning of "customers who ordered or bought".
- **Case-only stock codes:** 170 groups of stock codes (340 codes) differ only by letter case (for example 85123A and 85123a) and are counted as separate products.
- **Cross-check source:** the pandas cross-check (`python -m eval.run_crosscheck`) reads `raw_retail` from the database, not the raw file.
- **Missing description:** 4,382 raw rows have no description.

## 6. Join safety

Amounts live only on `fact_invoice_line`. The invoice and customer tables have one row per invoice or customer and carry no amounts, so joining them to the line table cannot repeat a money value. Summing `line_amount` after any join gives the same total as summing it on the line table alone. The check `tests/test_transform.py::test_joins_do_not_double_count` verifies this.

Sign convention for prompts: money and quantities on cancellation invoices are stored negative. "Value of cancelled/returned invoices" is reported as stored (negative, no ABS); only a count of units "returned" is reported positive (-SUM(quantity)).
