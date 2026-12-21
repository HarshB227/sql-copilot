"""Load the Online Retail II source (xlsx or csv) into public.raw_retail."""
import argparse
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine

from app.config import RAW_SCHEMA_SQL, settings
from app.db import make_engine, run_sql_file

COLUMNS = [
    "invoice", "stock_code", "description", "quantity",
    "invoice_date", "price", "customer_id", "country",
]
RENAMES = {
    "Invoice": "invoice", "InvoiceNo": "invoice",
    "StockCode": "stock_code", "Description": "description",
    "Quantity": "quantity", "InvoiceDate": "invoice_date",
    "Price": "price", "UnitPrice": "price",
    "Customer ID": "customer_id", "CustomerID": "customer_id",
    "Country": "country",
}


def read_source(path: Path) -> pd.DataFrame:
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        sheets = pd.read_excel(path, sheet_name=None, dtype={"Invoice": str, "StockCode": str})
        return pd.concat(sheets.values(), ignore_index=True)
    return pd.read_csv(path, dtype={"Invoice": str, "InvoiceNo": str, "StockCode": str})


def normalize_frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns=RENAMES)
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    df = df[COLUMNS].copy()
    df["invoice"] = df["invoice"].astype(str).str.strip()
    df["stock_code"] = df["stock_code"].astype(str).str.strip()
    customer = pd.to_numeric(df["customer_id"], errors="coerce")
    df["customer_id"] = customer.astype("Int64").astype("string")
    df["invoice_date"] = pd.to_datetime(df["invoice_date"])
    return df


def load_dataframe(df: pd.DataFrame, engine: Engine) -> int:
    run_sql_file(engine, RAW_SCHEMA_SQL)
    out = df.astype(object).where(df.notna(), None)
    # 8 columns x 5000 rows stays under the 65535 bind-parameter limit.
    out.to_sql(
        "raw_retail", engine, if_exists="append", index=False,
        method="multi", chunksize=5000,
    )
    return len(out)


def load_file(path: Path, engine: Engine) -> int:
    return load_dataframe(normalize_frame(read_source(path)), engine)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="path to .xlsx or .csv")
    args = parser.parse_args()
    n = load_file(args.source, make_engine(settings.database_url))
    print(f"loaded {n} rows into raw_retail")
