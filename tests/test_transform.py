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


def test_readonly_role_cannot_create_and_views_selectable(mini_db):
    ro = make_engine(settings.test_readonly_database_url)
    for bad in (
        "CREATE TEMP TABLE t(x int)",
        "CREATE TABLE public.t(x int)",
        "CREATE TABLE analytics.t(x int)",
    ):
        with pytest.raises(DBAPIError):
            with ro.connect() as conn:
                conn.execute(text(bad))
    for view in ("dim_product", "fact_invoice", "dim_customer", "fact_invoice_line"):
        assert scalar(ro, f"SELECT count(*) FROM analytics.{view}") > 0


def test_privileges_hold_without_the_read_only_flag(mini_db):
    ro = make_engine(settings.test_readonly_database_url)
    for bad in (
        "DELETE FROM analytics.fact_invoice_line",
        "UPDATE analytics.dim_product SET description = 'x'",
        "INSERT INTO analytics.dim_product (stock_code, description) VALUES ('x', 'y')",
        "CREATE TABLE analytics.t2(x int)",
    ):
        with pytest.raises(DBAPIError):
            with ro.connect() as conn:
                conn.execute(text("SET transaction_read_only = off"))
                conn.execute(text(bad))


def test_transform_rejects_invoice_with_two_customers(test_engine):
    import pandas as pd

    from app.config import TRANSFORM_SQL
    from app.db import run_sql_file
    from data.load_raw import load_dataframe

    raw = normalize_frame(read_source(MINI))
    bad = raw.iloc[[0]].copy()
    bad["customer_id"] = "99999"
    try:
        load_dataframe(pd.concat([raw, bad], ignore_index=True), test_engine)
        with pytest.raises(Exception, match="more than one customer"):
            run_sql_file(test_engine, TRANSFORM_SQL)
    finally:
        load_dataframe(raw, test_engine)
        run_sql_file(test_engine, TRANSFORM_SQL)


def _transform_with_shifted_line(test_engine, shift):
    """Shift one line of a multi-line invoice by `shift`, run transform, return
    (error or None, invoice_date of that invoice). Always restores the fixture."""
    import pandas as pd

    from app.config import TRANSFORM_SQL
    from app.db import run_sql_file
    from data.load_raw import load_dataframe

    raw = normalize_frame(read_source(MINI))
    inv = raw.loc[raw["invoice"] == "10001"]
    assert len(inv) >= 2
    changed = raw.copy()
    changed["invoice_date"] = pd.to_datetime(changed["invoice_date"])
    changed.loc[inv.index[1], "invoice_date"] += shift
    original = pd.to_datetime(raw.loc[inv.index[0], "invoice_date"])
    try:
        load_dataframe(changed, test_engine)
        try:
            run_sql_file(test_engine, TRANSFORM_SQL)
        except Exception as exc:
            return exc, original
        got = scalar(
            test_engine,
            "SELECT invoice_date FROM core.fact_invoice WHERE invoice_no = '10001'",
        )
        return got, original
    finally:
        load_dataframe(raw, test_engine)
        run_sql_file(test_engine, TRANSFORM_SQL)


def test_transform_accepts_same_day_timestamp_spread(test_engine):
    import pandas as pd

    got, original = _transform_with_shifted_line(test_engine, pd.Timedelta(minutes=4))
    assert not isinstance(got, Exception), got
    assert pd.Timestamp(got) == original


def test_transform_rejects_invoice_spanning_two_days(test_engine):
    import pandas as pd

    got, _ = _transform_with_shifted_line(test_engine, pd.Timedelta(days=1))
    assert isinstance(got, Exception)
    assert "more than one customer, country or date" in str(got)


def test_first_purchase_date_ignores_cancellations(test_engine):
    import pandas as pd

    from app.config import TRANSFORM_SQL
    from app.db import run_sql_file
    from data.load_raw import load_dataframe
    from eval.pandas_helpers import first_purchase

    def line(invoice, qty, when, cust):
        return {
            "invoice": invoice, "stock_code": "85123A", "description": "HEART",
            "quantity": qty, "invoice_date": pd.Timestamp(when), "price": 2.5,
            "customer_id": cust, "country": "France",
        }

    small = pd.DataFrame([
        line("C20001", -1, "2011-01-03 09:00", "70001"),  # cancellation first
        line("20002", 4, "2011-02-10 09:00", "70001"),
        line("C20003", -2, "2011-03-01 09:00", "70002"),  # cancellation only
    ])
    raw = normalize_frame(read_source(MINI))
    try:
        load_dataframe(normalize_frame(small), test_engine)
        run_sql_file(test_engine, TRANSFORM_SQL)
        sql_dates = dict(
            test_engine.connect().execute(
                text("SELECT customer_id, first_purchase_date FROM core.dim_customer")
            ).all()
        )
        pandas_dates = first_purchase(clean_frame(normalize_frame(small)))
    finally:
        load_dataframe(raw, test_engine)
        run_sql_file(test_engine, TRANSFORM_SQL)
    assert str(sql_dates["70001"]) == "2011-02-10"
    assert sql_dates["70002"] is None
    assert str(pandas_dates["70001"]) == "2011-02-10"
    assert pd.isna(pandas_dates["70002"])
