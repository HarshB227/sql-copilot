from app.definitions import Definitions

SCHEMA_TEXT = """Views (schema analytics; use the plain view names):
- fact_invoice_line(line_id, invoice_no, stock_code, quantity, unit_price, line_amount)  -- the only table with money
- fact_invoice(invoice_no, invoice_date, customer_id, country, is_cancellation)
- dim_customer(customer_id, country, first_purchase_date)  -- country = home country (country of the first invoice)
- dim_product(stock_code, description)
Join lines to invoices with: fact_invoice_line l JOIN fact_invoice i USING (invoice_no).
Join products with: JOIN dim_product p USING (stock_code). Join customers with: JOIN dim_customer c ON c.customer_id = i.customer_id.
Never sum an amount after joining to a table with several rows per key; always aggregate line_amount from fact_invoice_line."""


def definitions_text(defs: Definitions) -> str:
    lines = [f"- {name}: {m.label}. {' '.join(m.definition.split())} SQL: {m.sql}" for name, m in defs.metrics.items()]
    lines.append(f"- region means {defs.region_means}; the date field is {defs.date_field}.")
    lines.append(f"- as-of date: {defs.as_of_date.isoformat()}.")
    lines += [f"- {name}: {text}" for name, text in defs.relative_periods.items()]
    return "\n".join(lines)
