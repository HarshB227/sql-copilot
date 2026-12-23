"""Composable SQL templates: the first path of the pipeline (spec section 4)."""
from datetime import date

from app.dates import resolve_period
from app.schemas import Intent

MEASURES = {
    "revenue": "ROUND(SUM(l.line_amount), 2)",
    "gross_revenue": "ROUND(SUM(l.line_amount) FILTER (WHERE l.line_amount > 0), 2)",
    "orders": "COUNT(DISTINCT i.invoice_no) FILTER (WHERE NOT i.is_cancellation)",
    "unique_customers": "COUNT(DISTINCT i.customer_id)",
    "ordering_customers": "COUNT(DISTINCT i.customer_id) FILTER (WHERE NOT i.is_cancellation)",
    "units_sold": "SUM(l.quantity) FILTER (WHERE NOT i.is_cancellation)",
}
# dimension -> (select list, group/order expressions, order names)
DIMENSIONS = {
    "country": ("i.country AS country", ["i.country"], ["country"]),
    "month": (
        "date_trunc('month', i.invoice_date)::date AS month",
        ["date_trunc('month', i.invoice_date)::date"],
        ["month"],
    ),
    "day": ("i.invoice_date::date AS day", ["i.invoice_date::date"], ["day"]),
    "product": (
        "l.stock_code AS stock_code, p.description AS description",
        ["l.stock_code", "p.description"],
        ["stock_code"],
    ),
    "customer": ("i.customer_id AS customer_id", ["i.customer_id"], ["customer_id"]),
}


class TemplateInputError(ValueError):
    """Bad user-supplied input for a template; `field` is 'customer_id' or 'period'."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_template(intent: Intent, as_of: date) -> str | None:
    if intent.needs_free_form or intent.measure is None:
        return None
    if len(intent.group_by) > 2 or len(set(intent.group_by)) != len(intent.group_by):
        return None
    if intent.top_n is not None and intent.top_n < 1:
        return None

    measure = intent.measure
    select = [DIMENSIONS[d][0] for d in intent.group_by] + [f"{MEASURES[measure]} AS {measure}"]
    group_exprs = [e for d in intent.group_by for e in DIMENSIONS[d][1]]
    order_names = [n for d in intent.group_by for n in DIMENSIONS[d][2]]

    joins = ["fact_invoice_line l", "JOIN fact_invoice i USING (invoice_no)"]
    if "product" in intent.group_by:
        joins.append("JOIN dim_product p USING (stock_code)")

    where: list[str] = []
    for f in intent.filters:
        if f.field == "country":
            where.append(f"i.country = {_quote(f.value)}")
        elif f.field == "stock_code":
            where.append(f"l.stock_code = {_quote(f.value)}")
        elif f.field == "customer_id":
            if not (f.value.isascii() and f.value.isdigit()):
                raise TemplateInputError("customer_id", f"customer_id must be numeric, got {f.value!r}")
            # customer_id is text in every view, so compare against a string literal (digits only here)
            where.append(f"i.customer_id = '{f.value}'")
        else:
            raise ValueError(f"unsupported filter field {f.field!r}")
    if "customer" in intent.group_by:
        where.append("i.customer_id IS NOT NULL")
    try:
        start, end = resolve_period(intent.period, as_of)
    except (ValueError, OverflowError) as exc:
        raise TemplateInputError("period", f"invalid period: {exc}") from exc
    if start is not None:
        where.append(f"i.invoice_date >= DATE '{start.isoformat()}'")
    if end is not None:
        where.append(f"i.invoice_date < DATE '{end.isoformat()}'")

    parts = ["SELECT " + ", ".join(select), "FROM " + " ".join(joins)]
    if where:
        parts.append("WHERE " + " AND ".join(where))
    if group_exprs:
        parts.append("GROUP BY " + ", ".join(group_exprs))
    if intent.top_n is not None:
        direction = "ASC" if intent.order == "asc" else "DESC"
        # NULLS LAST: Postgres puts NULLs first on DESC (e.g. gross_revenue of an all-returns group);
        # dimension tiebreakers make top-N deterministic.
        tiebreak = "".join(f", {n}" for n in order_names)
        parts.append(f"ORDER BY {measure} {direction} NULLS LAST{tiebreak}")
        parts.append(f"LIMIT {intent.top_n}")
    elif order_names:
        parts.append("ORDER BY " + ", ".join(order_names))
    return "\n".join(parts)
