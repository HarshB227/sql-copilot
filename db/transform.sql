-- Rebuilds the cleaned star schema from public.raw_retail. Safe to re-run.
-- No percent signs allowed in this file (psycopg 3 simple-query rules).
DROP SCHEMA IF EXISTS analytics CASCADE;
DROP SCHEMA IF EXISTS core CASCADE;
CREATE SCHEMA core;
CREATE SCHEMA analytics;

-- Cleaning rules: no exact duplicates, product stock codes only (five leading
-- digits), price above zero, cancellations have negative quantity and sales
-- have positive quantity.
CREATE TABLE core.clean_lines AS
SELECT DISTINCT invoice, stock_code, description, quantity, invoice_date,
       price, customer_id, country
FROM public.raw_retail
WHERE stock_code ~ '^[0-9]{5}'
  AND price > 0
  AND ((left(invoice, 1) = 'C' AND quantity < 0)
    OR (left(invoice, 1) <> 'C' AND quantity > 0));

CREATE TABLE core.dim_product AS
SELECT DISTINCT ON (stock_code) stock_code, description
FROM (
    SELECT stock_code, trim(description) AS description, count(*) AS n
    FROM core.clean_lines
    GROUP BY stock_code, trim(description)
) d
ORDER BY stock_code, (description IS NULL), n DESC, description;
ALTER TABLE core.dim_product ADD PRIMARY KEY (stock_code);

CREATE TABLE core.fact_invoice AS
SELECT invoice AS invoice_no,
       min(invoice_date) AS invoice_date,
       min(customer_id) AS customer_id,
       min(country) AS country,
       (left(invoice, 1) = 'C') AS is_cancellation
FROM core.clean_lines
GROUP BY invoice;
ALTER TABLE core.fact_invoice ADD PRIMARY KEY (invoice_no);

CREATE TABLE core.dim_customer AS
SELECT customer_id,
       (array_agg(country ORDER BY invoice_date, invoice_no))[1] AS country,
       (min(invoice_date) FILTER (WHERE NOT is_cancellation))::date AS first_purchase_date
FROM core.fact_invoice
WHERE customer_id IS NOT NULL
GROUP BY customer_id;
ALTER TABLE core.dim_customer ADD PRIMARY KEY (customer_id);

-- The only table with money on it.
CREATE TABLE core.fact_invoice_line (
    line_id     bigserial PRIMARY KEY,
    invoice_no  text NOT NULL REFERENCES core.fact_invoice (invoice_no),
    stock_code  text NOT NULL REFERENCES core.dim_product (stock_code),
    quantity    integer NOT NULL,
    unit_price  numeric(12,4) NOT NULL,
    line_amount numeric(16,4) GENERATED ALWAYS AS (quantity * unit_price) STORED
);
INSERT INTO core.fact_invoice_line (invoice_no, stock_code, quantity, unit_price)
SELECT invoice, stock_code, quantity, price
FROM core.clean_lines
ORDER BY invoice, stock_code, quantity;

-- Guard: fact_invoice takes min() per invoice, valid only if each invoice has
-- a single customer, country and date.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM core.clean_lines GROUP BY invoice
        HAVING count(DISTINCT customer_id) > 1
            OR count(DISTINCT country) > 1
            OR count(DISTINCT invoice_date::date) > 1
    ) THEN
        RAISE EXCEPTION 'invoice has more than one customer, country or date';
    END IF;
END $$;

DROP TABLE core.clean_lines;

CREATE VIEW analytics.dim_product AS
    SELECT stock_code, description FROM core.dim_product;
CREATE VIEW analytics.fact_invoice AS
    SELECT invoice_no, invoice_date, customer_id, country, is_cancellation
    FROM core.fact_invoice;
CREATE VIEW analytics.dim_customer AS
    SELECT customer_id, country, first_purchase_date FROM core.dim_customer;
CREATE VIEW analytics.fact_invoice_line AS
    SELECT line_id, invoice_no, stock_code, quantity, unit_price, line_amount
    FROM core.fact_invoice_line;

REVOKE ALL ON SCHEMA core FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM copilot_ro;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM copilot_ro;
GRANT USAGE ON SCHEMA analytics TO copilot_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO copilot_ro;

ANALYZE;
