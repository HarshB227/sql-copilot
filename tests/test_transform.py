import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.config import settings
from app.db import make_engine
from data.clean_pandas import clean_frame
from data.load_raw import normalize_frame, read_source
from tests.conftest import MINI

pytestmark = pytest.mark.db


def scalar(engine, sql):
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar()


def test_cleaning_keeps_expected_lines(mini_db):
    # 11 raw rows - 1 duplicate - 1 POST - 1 zero price = 8 lines
    assert scalar(mini_db, "SELECT count(*) FROM core.fact_invoice_line") == 8


def test_net_and_gross_revenue(mini_db):
    net = scalar(mini_db, "SELECT sum(line_amount) FROM core.fact_invoice_line")
    gross = scalar(
        mini_db, "SELECT sum(line_amount) FROM core.fact_invoice_line WHERE line_amount > 0"
    )
    assert float(net) == pytest.approx(112.08)
    assert float(gross) == pytest.approx(117.18)


def test_orders_and_customers(mini_db):
    orders = scalar(
        mini_db, "SELECT count(*) FROM core.fact_invoice WHERE NOT is_cancellation"
    )
    assert orders == 4
    assert scalar(mini_db, "SELECT count(*) FROM core.dim_customer") == 3


def test_joins_do_not_double_count(mini_db):
    joined = scalar(
        mini_db,
        """
        SELECT sum(l.line_amount)
        FROM core.fact_invoice_line l
        JOIN core.fact_invoice i USING (invoice_no)
        LEFT JOIN core.dim_customer c ON c.customer_id = i.customer_id
        JOIN core.dim_product p USING (stock_code)
        """,
    )
    assert float(joined) == pytest.approx(112.08)


def test_revenue_by_country(mini_db):
    with mini_db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT i.country, sum(l.line_amount)
                FROM core.fact_invoice_line l JOIN core.fact_invoice i USING (invoice_no)
                GROUP BY i.country
                """
            )
        ).fetchall()
    got = {country: float(total) for country, total in rows}
    assert got == pytest.approx(
        {"United Kingdom": 62.82, "France": 12.75, "Germany": 36.51}
    )


def test_pandas_cleaner_matches_sql(mini_db):
    df = clean_frame(normalize_frame(read_source(MINI)))
    assert len(df) == 8
    assert df["line_amount"].sum() == pytest.approx(112.08)
    assert df.loc[~df["is_cancellation"], "invoice"].nunique() == 4


def test_readonly_role_sees_only_analytics(mini_db):
    ro = make_engine(settings.test_readonly_database_url)
    assert scalar(ro, "SELECT count(*) FROM fact_invoice_line") == 8
    for bad in (
        "SELECT * FROM core.fact_invoice_line",
        "SELECT * FROM public.raw_retail",
        "DELETE FROM fact_invoice_line",
        "UPDATE dim_product SET description = 'x'",
    ):
        with pytest.raises(DBAPIError):
            with ro.connect() as conn:
                conn.execute(text(bad))
