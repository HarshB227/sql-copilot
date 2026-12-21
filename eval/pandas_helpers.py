"""Shared pandas helpers for the cross-checks.

They derive the dimension facts straight from the cleaned line frame
(data.clean_pandas.clean_frame), following docs/data_dictionary.md.
"""
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd


def home_country(df: pd.DataFrame) -> pd.Series:
    """Country of each customer's earliest invoice (ties: lowest invoice number)."""
    inv = df[df["customer_id"].notna()].drop_duplicates("invoice")
    inv = inv.sort_values(["customer_id", "invoice_date", "invoice"])
    return inv.groupby("customer_id")["country"].first()


def first_purchase(df: pd.DataFrame) -> pd.Series:
    """Date of each customer's earliest non-cancellation invoice.

    Customers whose only invoices are cancellations stay in the result with
    NaT, like the NULL first_purchase_date in dim_customer.
    """
    known = df[df["customer_id"].notna()]
    first = known[~known["is_cancellation"]].groupby("customer_id")["invoice_date"].min()
    first = first.reindex(known["customer_id"].unique())
    return first.dt.date


def product_names(df: pd.DataFrame) -> pd.Series:
    """Most frequent trimmed description per stock code (ties: alphabetical)."""
    d = df.assign(description=df["description"].str.strip())
    d = d[d["description"].notna()]
    counts = d.groupby(["stock_code", "description"]).size().reset_index(name="n")
    counts = counts.sort_values(["stock_code", "n", "description"], ascending=[True, False, True])
    return counts.groupby("stock_code")["description"].first()


def in_range(df: pd.DataFrame, start: str, end: str) -> pd.Series:
    """Mask for start <= invoice_date < end (date literals, end exclusive)."""
    return (df["invoice_date"] >= pd.Timestamp(start)) & (df["invoice_date"] < pd.Timestamp(end))


def month_start(series: pd.Series) -> pd.Series:
    """First day of the month, as a date, for each timestamp."""
    return series.dt.to_period("M").dt.to_timestamp().dt.date


def rows(obj) -> list[tuple]:
    """Series or DataFrame to a list of row tuples (index becomes first columns)."""
    obj = obj.rename_axis(None)
    if isinstance(obj, pd.Series):
        obj = obj.rename("value")
    else:
        obj = obj.copy()
        obj.columns = [f"c{i}" for i in range(obj.shape[1])]
    return list(obj.rename_axis("key").reset_index().itertuples(index=False, name=None))


def round_half_up(value: float, places: int) -> float:
    """Round like SQL ROUND on an exact number: halves go away from zero.

    Float averages land a hair under exact half-cents (677.185 is stored as
    677.18499...), so settle the value at 8 decimals before rounding.
    """
    exact = Decimal(repr(round(float(value), 8)))
    return float(exact.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
