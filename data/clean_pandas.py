"""Independent pandas version of the cleaning rules in db/transform.sql.

Used to cross-check SQL results. Keep the rules identical to transform.sql.
"""
import pandas as pd


def clean_frame(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.drop_duplicates()
    df = df[df["stock_code"].str.match(r"^[0-9]{5}")]
    df = df[df["price"] > 0]
    is_cancel = df["invoice"].str.startswith("C")
    df = df[(is_cancel & (df["quantity"] < 0)) | (~is_cancel & (df["quantity"] > 0))]
    df = df.assign(
        is_cancellation=df["invoice"].str.startswith("C"),
        line_amount=df["quantity"] * df["price"].astype(float),
    )
    return df.reset_index(drop=True)
