"""Compute the answer from returned rows (pandas) and explain it with the agreed definitions."""
import math
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import pandas as pd

from app.definitions import Definitions
from app.llm import LLMClient
from app.schemas import Intent

MONEY_COLUMNS = ("revenue", "gross_revenue")
EXPLAIN_PROMPT = """TASK: EXPLAIN
Explain the answer to the business question in one to three plain sentences.
Use ONLY numbers that appear in the data summary. Do not invent causes, trends or percentages.

Definitions in force:
{definitions}

Data summary: {summary}
First rows: {rows}

QUESTION: {question}"""
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(\s*%)?")
# Years and ISO dates are ignored, but not when they are part of a longer number such as 2019.50.
_YEAR_DATE = re.compile(r"(?<![\d.,])(?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?(?![\d]|[.,]\d)")


def _is_money(name: str) -> bool:
    return name in MONEY_COLUMNS or name.endswith("_amount")


def _is_number(value) -> bool:
    """True for ints, floats and Decimals (not booleans)."""
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float)) or hasattr(value, "as_tuple")


def _is_null(value) -> bool:
    return value is None or (isinstance(value, float) and value != value)


def summarize(columns: list[str], rows: list[tuple]) -> dict:
    df = pd.DataFrame(rows, columns=columns, dtype=object)
    numeric = {}
    for name in df.columns:
        present = [v for v in df[name] if not _is_null(v)]
        if present and all(_is_number(v) for v in present):
            series = pd.Series([float(v) for v in present])
            numeric[name] = {
                "sum": float(series.sum()), "mean": float(series.mean()),
                "min": float(series.min()), "max": float(series.max()),
            }
    top = {c: (None if _is_null(v) else v) for c, v in zip(columns, rows[0])} if rows else {}
    return {"row_count": len(rows), "columns": list(columns), "numeric": numeric, "top_row": top}


def _fmt(name: str, value) -> str:
    if _is_null(value):
        return "no value"
    if isinstance(value, (date, datetime)) or not _is_number(value):
        return str(value)
    if hasattr(value, "is_finite"):  # Decimal
        if not value.is_finite():
            return str(value)
        number = value
    else:
        if not math.isfinite(value):
            return str(value)
        number = value
    if _is_money(name):
        return f"{number:,.2f}"
    if number == int(number):
        return f"{int(number):,}"
    return f"{number:,.2f}"


def _label(name: str) -> str:
    return name.replace("_", " ")


def plain_answer(question: str, columns, rows, truncated: bool) -> str:
    if not rows:
        return "No rows matched this question."
    tail = f" (showing the first {len(rows)} rows only)" if truncated else ""
    if len(rows) == 1 and len(columns) == 1:
        return f"{_label(columns[0]).capitalize()} is {_fmt(columns[0], rows[0][0])}.{tail}"
    first = ", ".join(f"{_label(c)} {_fmt(c, v)}" for c, v in zip(columns, rows[0]))
    if len(rows) == 1:
        return f"1 row returned{tail}: {first}." if first else f"1 row returned{tail}."
    return f"{len(rows)} rows returned{tail}. The first row is {first}." if first else f"{len(rows)} rows returned{tail}."


def _to_decimal(value) -> Decimal | None:
    try:
        d = value if isinstance(value, Decimal) else Decimal(repr(round(float(value), 9)))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    return d if d.is_finite() else None


def _canonical_numbers(columns, rows) -> set[Decimal]:
    raw = [len(rows)]
    for stats in summarize(columns, rows)["numeric"].values():
        raw.extend(stats.values())
    raw.extend(v for row in rows for v in row if _is_number(v) and not _is_null(v))
    out = set()
    for v in raw:
        d = _to_decimal(v)
        if d is not None:
            out.add(d)
    return out


def _matches(token: Decimal, decimals: int, allowed: set[Decimal]) -> bool:
    """A token matches a value when it equals the value, or the value rounded to the token's
    own precision (only 0 to 2 decimals count as a rounding). Never a loose numeric closeness."""
    if decimals > 2:
        return token in allowed
    quantum = Decimal(1).scaleb(-decimals)
    for a in allowed:
        if a == token:
            return True
        if a.quantize(quantum, rounding=ROUND_HALF_UP) == token or round(a, decimals) == token:
            return True
    return False


def numbers_supported(text: str, columns, rows) -> bool:
    cleaned = _YEAR_DATE.sub(" ", text)
    allowed = _canonical_numbers(columns, rows)
    for match in _NUMBER.finditer(cleaned):
        if match.group(1):  # a percentage is derived, never read from the data
            return False
        token = match.group(0).replace(",", "").strip()
        try:
            number = Decimal(token)
        except InvalidOperation:
            return False
        decimals = max(0, -number.as_tuple().exponent)
        if not _matches(number, decimals, allowed):
            return False
    return True


def definitions_used(columns: list[str], defs: Definitions, intent: Intent | None) -> list[str]:
    names = {c for c in columns if c in defs.metrics}
    if intent is not None and intent.measure in defs.metrics:
        names.add(intent.measure)
    lines = [f"{defs.metrics[n].label}: {' '.join(defs.metrics[n].definition.split())}" for n in sorted(names)]
    grouped = (intent is not None and "country" in intent.group_by) or "country" in columns
    if lines and grouped:
        lines.append(f"Region means {defs.region_means}.")
    if lines and intent is not None and intent.period.kind != "all":
        lines.append(f"Dates are relative to the as-of date {defs.as_of_date.isoformat()}.")
    return lines


def explain(
    question: str,
    columns: list[str],
    rows: list[tuple],
    truncated: bool,
    defs: Definitions,
    intent: Intent | None,
    llm: LLMClient | None,
) -> tuple[str, list[str]]:
    used = definitions_used(columns, defs, intent)
    answer = plain_answer(question, columns, rows, truncated)
    if llm is not None and rows:
        prompt = EXPLAIN_PROMPT.format(
            definitions="\n".join(used) or "(none)",
            summary=summarize(columns, rows),
            rows=[list(r) for r in rows[:5]],
            question=" ".join(question.split()),
        )
        try:
            text = (llm.complete_text(prompt) or "").strip()
        except Exception:  # noqa: BLE001 - any LLM failure falls back to the deterministic answer
            text = ""
        if text and numbers_supported(text, columns, rows):
            answer = text
    return answer, used
