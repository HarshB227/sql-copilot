"""Audit public.raw_retail: keys, duplicates, nulls, returns, cancellations."""
from pathlib import Path

from sqlalchemy import Engine, text

from app.config import ROOT, settings
from app.db import make_engine

PRODUCT_CODE = "'^[0-9]{5}'"

SCALAR_CHECKS = {
    "total_rows": "SELECT count(*) FROM raw_retail",
    "exact_duplicate_rows": (
        "SELECT (SELECT count(*) FROM raw_retail) - "
        "(SELECT count(*) FROM (SELECT DISTINCT * FROM raw_retail) d)"
    ),
    "null_customer_id": "SELECT count(*) FROM raw_retail WHERE customer_id IS NULL",
    "null_description": "SELECT count(*) FROM raw_retail WHERE description IS NULL",
    "cancellation_rows": "SELECT count(*) FROM raw_retail WHERE left(invoice, 1) = 'C'",
    "cancellation_positive_qty": (
        "SELECT count(*) FROM raw_retail WHERE left(invoice, 1) = 'C' AND quantity > 0"
    ),
    "noncancel_nonpositive_qty": (
        "SELECT count(*) FROM raw_retail WHERE left(invoice, 1) <> 'C' AND quantity <= 0"
    ),
    "nonpositive_price_rows": "SELECT count(*) FROM raw_retail WHERE price <= 0",
    "non_product_rows": (
        f"SELECT count(*) FROM raw_retail WHERE stock_code !~ {PRODUCT_CODE}"
    ),
    "distinct_invoices": "SELECT count(DISTINCT invoice) FROM raw_retail",
    "distinct_customers": "SELECT count(DISTINCT customer_id) FROM raw_retail",
    "distinct_stock_codes": "SELECT count(DISTINCT stock_code) FROM raw_retail",
    "invoices_multi_customer": (
        "SELECT count(*) FROM (SELECT invoice FROM raw_retail "
        "WHERE customer_id IS NOT NULL GROUP BY invoice "
        "HAVING count(DISTINCT customer_id) > 1) t"
    ),
    "invoices_multi_country": (
        "SELECT count(*) FROM (SELECT invoice FROM raw_retail GROUP BY invoice "
        "HAVING count(DISTINCT country) > 1) t"
    ),
    "invoices_multi_date": (
        "SELECT count(*) FROM (SELECT invoice FROM raw_retail GROUP BY invoice "
        "HAVING count(DISTINCT invoice_date) > 1) t"
    ),
    "stock_codes_multi_description": (
        "SELECT count(*) FROM (SELECT stock_code FROM raw_retail "
        "WHERE description IS NOT NULL GROUP BY stock_code "
        "HAVING count(DISTINCT description) > 1) t"
    ),
    "min_invoice_date": "SELECT min(invoice_date) FROM raw_retail",
    "max_invoice_date": "SELECT max(invoice_date) FROM raw_retail",
}


def run_audit(engine: Engine) -> dict[str, object]:
    with engine.connect() as conn:
        return {
            name: conn.execute(text(sql)).scalar()
            for name, sql in SCALAR_CHECKS.items()
        }


def top_non_product_codes(engine: Engine, limit: int = 15) -> list[tuple[str, int]]:
    sql = (
        f"SELECT stock_code, count(*) AS n FROM raw_retail "
        f"WHERE stock_code !~ {PRODUCT_CODE} "
        f"GROUP BY stock_code ORDER BY n DESC, stock_code LIMIT :limit"
    )
    with engine.connect() as conn:
        return [(r[0], r[1]) for r in conn.execute(text(sql), {"limit": limit})]


def render_markdown(results: dict[str, object], top_codes: list[tuple[str, int]]) -> str:
    lines = ["# Data audit report", "", "| check | value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in results.items()]
    lines += ["", "## Most frequent non-product stock codes", "", "| stock_code | rows |", "|---|---|"]
    lines += [f"| {code} | {n} |" for code, n in top_codes]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    engine = make_engine(settings.database_url)
    report = render_markdown(run_audit(engine), top_non_product_codes(engine))
    out = Path(ROOT) / "data" / "audit_report.md"
    out.write_text(report, encoding="utf-8")
    print(report)
