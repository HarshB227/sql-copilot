import math
from datetime import date, datetime, time, timezone
from decimal import Decimal

import numpy as np
import pandas as pd


def _norm(value):
    if isinstance(value, np.generic):
        value = value.item()  # np.int64 -> int, np.bool_ -> bool, np.datetime64 -> datetime
    if value is None or value is pd.NaT or value is pd.NA:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 2) + 0.0  # + 0.0 turns -0.0 into 0.0
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        if value.time() == time(0):
            return value.date().isoformat()
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def normalize_rows(rows, order_matters: bool = False) -> list[tuple]:
    out = [tuple(_norm(v) for v in row) for row in rows]
    if not order_matters:
        out.sort(key=lambda row: tuple(str(v) for v in row))
    return out


def results_match(a, b, order_matters: bool = False) -> bool:
    return normalize_rows(a, order_matters) == normalize_rows(b, order_matters)
