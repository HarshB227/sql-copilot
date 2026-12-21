from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import text

from data.load_raw import COLUMNS, normalize_frame, read_source

MINI = Path(__file__).parent / "fixtures" / "mini_retail.csv"


def test_read_and_normalize_maps_columns_and_customer_ids():
    df = normalize_frame(read_source(MINI))
    assert list(df.columns) == COLUMNS
    assert len(df) == 11
    assert df.loc[0, "customer_id"] == "12346"  # "12346.0" becomes "12346"
    assert pd.isna(df.loc[5, "customer_id"])  # missing stays missing
    assert str(df["invoice_date"].dtype).startswith("datetime64")


def test_normalize_accepts_alternate_column_names():
    raw = pd.DataFrame(
        {
            "InvoiceNo": ["1"], "StockCode": ["22752"], "Description": ["X"],
            "Quantity": [1], "InvoiceDate": ["2011-01-01"], "UnitPrice": [1.5],
            "CustomerID": [1.0], "Country": ["France"],
        }
    )
    assert list(normalize_frame(raw).columns) == COLUMNS


def test_normalize_rejects_missing_columns():
    with pytest.raises(ValueError, match="missing columns"):
        normalize_frame(pd.DataFrame({"Invoice": ["1"]}))


@pytest.mark.db
def test_load_file_writes_all_rows(mini_raw):
    with mini_raw.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM raw_retail")).scalar() == 11
        assert (
            conn.execute(
                text("SELECT count(*) FROM raw_retail WHERE customer_id IS NULL")
            ).scalar()
            == 1
        )
