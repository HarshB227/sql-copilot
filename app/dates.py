from datetime import date, timedelta

from app.schemas import Period


def _need(value, name: str, kind: str):
    if value is None:
        raise ValueError(f"period kind {kind!r} needs {name}")
    return value


def _month_start(year: int, month: int) -> date:
    if not 1 <= month <= 12:
        raise ValueError(f"invalid month {month}")
    return date(year, month, 1)


def _next_month(d: date) -> date:
    return date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)


def resolve_period(period: Period, as_of: date) -> tuple[date | None, date | None]:
    """Return the half-open interval [start, end); a None bound is unbounded."""
    kind = period.kind
    one_day = timedelta(days=1)
    if kind == "all":
        return None, None
    if kind == "last_month":
        this_month = as_of.replace(day=1)
        return (this_month - one_day).replace(day=1), this_month
    if kind == "last_n_days":
        n = _need(period.n, "n", kind)
        if n < 1:
            raise ValueError("n must be at least 1")
        return as_of - timedelta(days=n - 1), as_of + one_day
    if kind == "this_year":
        return date(as_of.year, 1, 1), as_of + one_day
    if kind == "year":
        y = _need(period.year, "year", kind)
        return date(y, 1, 1), date(y + 1, 1, 1)
    if kind == "month":
        y = _need(period.year, "year", kind)
        start = _month_start(y, _need(period.month, "month", kind))
        return start, _next_month(start)
    if kind == "quarter":
        y = _need(period.year, "year", kind)
        q = _need(period.quarter, "quarter", kind)
        if q not in (1, 2, 3, 4):
            raise ValueError(f"invalid quarter {q}")
        start = date(y, 3 * (q - 1) + 1, 1)
        end = date(y + 1, 1, 1) if q == 4 else date(y, 3 * q + 1, 1)
        return start, end
    if kind == "between":
        start = date.fromisoformat(_need(period.start, "start", kind))
        end = date.fromisoformat(_need(period.end, "end", kind))
        return start, end + one_day
    raise ValueError(f"unknown period kind {kind!r}")
