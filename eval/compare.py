from datetime import date, datetime
from decimal import Decimal


def _norm(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 2) + 0.0  # + 0.0 turns -0.0 into 0.0
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def normalize_rows(rows, order_matters: bool = False) -> list[tuple]:
    out = [tuple(_norm(v) for v in row) for row in rows]
    if not order_matters:
        out.sort(key=lambda row: tuple(str(v) for v in row))
    return out


def results_match(a, b, order_matters: bool = False) -> bool:
    return normalize_rows(a, order_matters) == normalize_rows(b, order_matters)
