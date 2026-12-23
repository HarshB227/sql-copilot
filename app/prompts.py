from app.definitions import Definitions

# Distinct fact_invoice.country values in the real data, hardcoded from
# SELECT DISTINCT country FROM analytics.fact_invoice ORDER BY 1 (case-sensitive order, as the database sorts it).
COUNTRIES = (
    "Australia", "Austria", "Bahrain", "Belgium", "Bermuda", "Brazil", "Canada", "Channel Islands",
    "Cyprus", "Czech Republic", "Denmark", "EIRE", "European Community", "Finland", "France",
    "Germany", "Greece", "Hong Kong", "Iceland", "Israel", "Italy", "Japan", "Korea", "Lebanon",
    "Lithuania", "Malta", "Netherlands", "Nigeria", "Norway", "Poland", "Portugal", "RSA",
    "Saudi Arabia", "Singapore", "Spain", "Sweden", "Switzerland", "Thailand",
    "United Arab Emirates", "United Kingdom", "Unspecified", "USA", "West Indies",
)
_COUNTRY_NOTE = (
    "Country values (exact spelling): " + ", ".join(COUNTRIES) + ". "
    "Aliases: Ireland = EIRE, UK or England or Britain = United Kingdom, America or US = USA, "
    "South Africa = RSA, UAE = United Arab Emirates, South Korea = Korea."
)

SCHEMA_TEXT = f"""Views (schema analytics; use the plain view names):
- fact_invoice_line(line_id bigint, invoice_no text, stock_code text, quantity integer, unit_price numeric, line_amount numeric)  -- the only table with money
- fact_invoice(invoice_no text, invoice_date timestamp, customer_id text, country text, is_cancellation boolean)
- dim_customer(customer_id text, country text, first_purchase_date date)  -- country = home country (country of the first invoice)
- dim_product(stock_code text, description text)
customer_id is TEXT: compare it with a quoted string such as customer_id = '12347', never a bare number.
{_COUNTRY_NOTE}
Join lines to invoices with: fact_invoice_line l JOIN fact_invoice i USING (invoice_no).
Join products with: JOIN dim_product p USING (stock_code). Join customers with: JOIN dim_customer c ON c.customer_id = i.customer_id.
Never sum an amount after joining to a table with several rows per key; always aggregate line_amount from fact_invoice_line."""


def definitions_text(defs: Definitions) -> str:
    lines = [f"- {name}: {m.label}. {' '.join(m.definition.split())} SQL: {m.sql}" for name, m in defs.metrics.items()]
    lines.append(f"- region means {defs.region_means}; the date field is {defs.date_field}.")
    lines.append(f"- as-of date: {defs.as_of_date.isoformat()}.")
    lines += [f"- {name}: {text}" for name, text in defs.relative_periods.items()]
    return "\n".join(lines)
