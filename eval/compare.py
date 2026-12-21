import itertools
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


def _lenient_value(value):
    """Like _norm, but numbers keep full precision (tolerance is applied later).

    Integers stay ints so ids and counts compare exactly; Decimals/floats become floats.
    """
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, bool):
        return _norm(value)
    if isinstance(value, int):
        return value
    if isinstance(value, (float, Decimal)):
        number = float(value)
        return None if number != number else number
    return _norm(value)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if _is_number(a) and _is_number(b):
        if a == b:  # exact ints, equal floats, matching infinities
            return True
        if isinstance(a, int) and isinstance(b, int):
            return False
        a, b = float(a), float(b)
        if math.isinf(a) or math.isinf(b):
            return False
        biggest = max(abs(a), abs(b))
        tolerance = max(5e-5, 1e-6 * biggest, 0.005 if min(abs(a), abs(b)) >= 1 else 0.0)
        return abs(a - b) <= tolerance  # nan/inf differences compare False
    if _is_number(a) or _is_number(b):
        return False
    return type(a) is type(b) and a == b


def _sort_key(value):
    if value is None:
        return (0, 0.0, "")
    if _is_number(value):
        return (1, round(float(value), 2), "")
    return (2, 0.0, str(value))


_MATCHING_CAP = 400  # Kuhn matching is recursive and O(n^2); beyond this we trust sort+zip only


def _multiset_close(xs, ys, close, ordered: bool) -> bool:
    """Equal-length sequences match element-wise (ordered) or under some one-to-one pairing."""
    if len(xs) != len(ys):
        return False
    if ordered:
        return all(close(x, y) for x, y in zip(xs, ys))
    key = lambda item: _item_key(item)  # noqa: E731
    sx, sy = sorted(xs, key=key), sorted(ys, key=key)
    if all(close(x, y) for x, y in zip(sx, sy)):
        return True
    # Rounded sort keys can split values that are within tolerance: fall back to real matching.
    if len(xs) > _MATCHING_CAP:
        return False
    adjacency = [[j for j, y in enumerate(ys) if close(x, y)] for x in xs]
    owner = [-1] * len(ys)

    def augment(i, seen):
        for j in adjacency[i]:
            if j in seen:
                continue
            seen.add(j)
            if owner[j] < 0 or augment(owner[j], seen):
                owner[j] = i
                return True
        return False

    return all(augment(i, set()) for i in range(len(xs)))


def _item_key(item):
    if isinstance(item, tuple):
        return tuple(_sort_key(v) for v in item)
    return _sort_key(item)


def _row_close(r, g) -> bool:
    return len(r) == len(g) and all(_close(p, q) for p, q in zip(r, g))


def _assignments(candidates, used=()):
    """Yield every injective choice of one candidate per reference column (backtracking)."""
    if len(used) == len(candidates):
        yield used
        return
    for j in candidates[len(used)]:
        if j not in used:
            yield from _assignments(candidates, used + (j,))


_ASSIGNMENT_CAP = 2000  # max full column assignments verified against rows


def results_match_lenient(reference, got, order_matters: bool = False) -> bool:
    ref = [tuple(_lenient_value(v) for v in row) for row in reference]
    out = [tuple(_lenient_value(v) for v in row) for row in got]
    if len(ref) != len(out):
        return False
    if not ref:
        return True
    ref_cols, got_cols = list(zip(*ref)), list(zip(*out))
    if len(got_cols) < len(ref_cols):
        return False
    candidates = [
        [j for j, gc in enumerate(got_cols) if _multiset_close(rc, gc, _close, order_matters)]
        for rc in ref_cols
    ]
    if any(not c for c in candidates):
        return False
    for tried, assignment in enumerate(_assignments(candidates)):
        if tried >= _ASSIGNMENT_CAP:
            break
        aligned = [tuple(row[j] for j in assignment) for row in out]
        if _multiset_close(ref, aligned, _row_close, order_matters):
            return True
    return False
