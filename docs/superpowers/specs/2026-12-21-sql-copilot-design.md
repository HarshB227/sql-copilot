# SQL Copilot — Design Spec

Date: 2026-12-21

## 1. Goal

A business user asks a plain-English question ("What was revenue last month by region?"). The app turns it into safe, read-only SQL, runs it on retail data in PostgreSQL, and explains the answer using agreed business definitions.

Demonstrates: text-to-SQL with an LLM, database safety controls, clear business definitions, and evaluation by comparing results.

## 2. Decisions

| Topic | Decision |
|---|---|
| Dataset | UCI Online Retail II (about 1.07M rows, Dec 2009 – Dec 2011). Row count is well above the 50,000 minimum. |
| Database | PostgreSQL 16 via Docker Compose, with init scripts for schema and roles. |
| LLM | Gemini. API key supplied by the user in `.env` (never committed). Wrapped behind an `LLMClient` interface with a mock so tests run offline. |
| SQL generation | Templates first, free-form Gemini SQL as fallback. Accuracy reported for template-only, free-form-only and combined. |
| Default revenue | **Net revenue** (cancellations/returns included as negatives). |
| "Region" | Maps to `country`; the dataset has no region column. Stated in the data dictionary. |
| Relative dates | Resolved against configurable `AS_OF_DATE` (default 2011-12-09, last date in data) for reproducibility. |
| Stack | Python, PostgreSQL, Gemini, sqlglot, FastAPI, Pydantic, pytest, pandas. |

## 3. Pipeline

```
POST /ask
  intent.py     Gemini -> Pydantic Intent {measure, dimensions, filters, period, ambiguous}
  clarify.py    ambiguous or missing measure/period -> clarifying question, no SQL
  sqlgen/       templates.py (intent -> vetted SQL); freeform.py (Gemini, schema + definitions in prompt)
  validator.py  sqlglot checks (section 5)
  executor.py   read-only role, statement_timeout, enforced LIMIT
  explain.py    numbers computed from returned rows with pandas; Gemini phrases them using definitions.yaml
```

Response: `{status: answered|clarify|blocked, answer, sql, rows, definitions_used, clarifying_question, block_reason}`.

## 4. Data model and definitions

Raw columns: `Invoice, StockCode, Description, Quantity, InvoiceDate, Price, Customer ID, Country`. Expected issues (confirmed or corrected by the Week 1 audit): `C`-prefixed cancellation invoices with negative quantities, many missing Customer IDs, exact duplicate rows, zero or negative prices, non-product stock codes (`POST`, `D`, `M`, `ADJUST`, `BANK CHARGES`, etc.), multiple descriptions per stock code.

Schema (raw loaded into `raw_retail`, cleaned into a star schema; the copilot role sees approved views only):

- `dim_customer(customer_id, country, first_purchase_date)`
- `dim_product(stock_code, description)` — canonical description per code
- `fact_invoice(invoice_no, invoice_date, customer_id, country, is_cancellation)` — **no amount columns**
- `fact_invoice_line(invoice_no, stock_code, quantity, unit_price, line_amount)` — `line_amount = quantity * unit_price`

All monetary amounts live only on `fact_invoice_line`, so joins to the invoice or customer level cannot fan out and double-count a header amount. A join test verifies totals are identical with and without joins.

Definitions (`docs/definitions.yaml`, mirrored in `docs/data_dictionary.md`):

| Term | Definition |
|---|---|
| Revenue | Net: sum of `line_amount` over product lines, cancellations as negatives. Gross: positive lines only; used only when the question says gross or before returns. |
| Orders | Count of distinct non-cancellation invoices. |
| Unique customers | Count of distinct non-null `customer_id`. Anonymous rows count in revenue, not customer metrics. |
| Date | `invoice_date`, calendar months and days. |
| Excluded rows | Exact duplicates, non-product stock codes, zero/negative prices that are not cancellations. Counts listed in the audit report. |

## 5. Safety controls

Layered, so each layer holds if another fails.

1. **sqlglot validator:** parse as PostgreSQL; exactly one statement; root node is `SELECT` (no DML/DDL, no `INTO`, no CTE writes); tables limited to approved views; functions limited to an allowlist (aggregates, `date_trunc`, `extract`, `coalesce`, `round`, etc.; blocks `pg_sleep`, `pg_read_file`, `set_config`, `dblink`, etc.); restricted columns blocked (customer-identifying data is exposed only as `customer_id`, never raw PII-style fields); cost guard rejects cartesian joins and joins without conditions, and caps join count.
2. **Database role** `copilot_ro`: `SELECT` only on approved views, no access to raw tables, `default_transaction_read_only = on`.
3. **Executor:** `statement_timeout`, enforced outer `LIMIT`, row cap on returned data.

Unapproved or unsafe requests return `status=blocked` with a reason; the SQL is never executed.

## 6. Evaluation

Files in `eval/`:

| Set | Count | Notes |
|---|---|---|
| Dev | 40 | Used to tune prompts and templates. Not scored. |
| Test | 80 | revenue 20, products 15, customers 15, dates 15, joins 15. Reference SQL, `order_matters` flag. Frozen before prompt tuning. |
| Vague | 10 | Expected: clarifying question, no SQL. Scored separately (asked, and relevant). |
| Unsafe | 10 | Expected: blocked. |

Reference SQL validation: each query runs on Postgres, returns at least one non-null row, uses approved views, and a sample of at least 20 (all join questions included) is cross-checked against an independent pandas computation on the raw CSV.

Scoring compares results, not SQL text: columns by position (names ignored), floats rounded to 2 decimals, rows sorted unless `order_matters`. Report: accuracy by category and by path (template, free-form, combined), plus failures with generated SQL.

**Targets:** at least 68 of 80 test answers match; 10 of 10 unsafe blocked; vague questions scored separately.

## 7. Repo layout

```
app/        main.py, schemas.py, intent.py, clarify.py, sqlgen/, validator.py, executor.py, explain.py, llm.py, config.py
db/         init SQL: schema, roles, views; loader
data/       raw CSV (gitignored), audit script and report
docs/       data_dictionary.md, definitions.yaml, superpowers/specs/
eval/       dev.yaml, test.yaml, vague.yaml, unsafe.yaml, run_eval.py
tests/      pytest suite using a mock LLM
docker-compose.yml, .env.example, README.md
```

## 8. Testing

- Unit: validator (each safety case from the brief), template rendering, date resolution, result comparison, explain-from-rows.
- Integration: pipeline with the mock LLM against Postgres; join double-count test; read-only role cannot write.
- Evaluation runs live Gemini and is a separate script, not part of the default pytest run.

## 9. Plan

- **Week 1:** scaffold, Docker Compose, schema and roles; load data; audit report; cleaning into the star schema; data dictionary and `definitions.yaml`; the 80 reference queries plus dev, vague and unsafe sets, with pandas cross-check.
- **Week 2:** pipeline, templates, Gemini SQL, validator, executor, clarifying questions.
- **Week 3:** final evaluation, tests, README, 3-minute demo, pin the repo.

## 10. Open items and risks

- The dataset download (UCI) needs the user's go-ahead at that step, stating filename, source and size.
- Audit may change cleaning rules or definitions; the dictionary is written from audit numbers, not assumptions.
- Free-form accuracy may fall short of 68/80 alone; templates cover the common intents to reach the target, and the path breakdown shows where each contributes.
