from datetime import date

import pytest

from app.config import settings
from app.executor import Executor
from app.schemas import Filter, Intent, Period
from app.sqlgen.templates import TemplateInputError, render_template
from app.validator import validate
from eval.compare import results_match_lenient

AS_OF = date(2011, 12, 9)


def sql_for(**kwargs) -> str:
    sql = render_template(Intent(**kwargs), AS_OF)
    assert sql is not None
    assert "%" not in sql
    assert validate(sql).ok, validate(sql).reason
    return sql


def test_returns_none_when_free_form_or_no_measure_or_too_many_groups():
    assert render_template(Intent(), AS_OF) is None
    assert render_template(Intent(measure="revenue", needs_free_form=True), AS_OF) is None
    assert render_template(Intent(measure="revenue", group_by=["country", "month", "day"]), AS_OF) is None
    assert render_template(Intent(measure="revenue", group_by=["country", "country"]), AS_OF) is None
    assert render_template(Intent(measure="revenue", top_n=0), AS_OF) is None


def test_net_revenue_default_and_period_bounds():
    sql = sql_for(measure="revenue", period=Period(kind="last_month"))
    assert "SUM(l.line_amount)" in sql
    assert "DATE '2011-11-01'" in sql and "DATE '2011-12-01'" in sql
    assert "line_amount > 0" not in sql


def test_gross_revenue_uses_a_positive_filter():
    assert "FILTER (WHERE l.line_amount > 0)" in sql_for(measure="gross_revenue")


def test_orders_and_customers_use_the_agreed_definitions():
    assert "NOT i.is_cancellation" in sql_for(measure="orders")
    assert "COUNT(DISTINCT i.customer_id)" in sql_for(measure="unique_customers")
    ordering = sql_for(measure="ordering_customers")
    assert "COUNT(DISTINCT i.customer_id) FILTER (WHERE NOT i.is_cancellation)" in ordering


def test_group_by_product_joins_the_product_dimension_and_top_n_orders_desc():
    sql = sql_for(measure="units_sold", group_by=["product"], top_n=5)
    assert "JOIN dim_product p USING (stock_code)" in sql
    assert "ORDER BY units_sold DESC" in sql and sql.rstrip().endswith("LIMIT 5")


def test_ascending_order_and_customer_grouping_excludes_null_customers():
    sql = sql_for(measure="revenue", group_by=["customer"], top_n=3, order="asc")
    assert "i.customer_id IS NOT NULL" in sql
    assert "ORDER BY revenue ASC" in sql


def test_filters_are_quoted_and_customer_id_must_be_numeric():
    sql = sql_for(measure="revenue", filters=[Filter(field="country", value="Cote d'Ivoire")])
    assert "i.country = 'Cote d''Ivoire'" in sql
    for bad in ("1; DROP TABLE x", "abc", "", "١٢٣", "12 3", "-5"):  # includes non-ASCII digits
        with pytest.raises(TemplateInputError) as err:
            render_template(Intent(measure="revenue", filters=[Filter(field="customer_id", value=bad)]), AS_OF)
        assert err.value.field == "customer_id" and isinstance(err.value, ValueError)


def test_customer_id_is_emitted_as_a_string_literal():
    sql = sql_for(measure="revenue", filters=[Filter(field="customer_id", value="12347")])
    assert "i.customer_id = '12347'" in sql


@pytest.mark.db
def test_customer_id_filter_runs_through_the_real_executor(mini_db):
    ex = Executor(settings.test_readonly_database_url)
    cid = ex.run("SELECT customer_id FROM fact_invoice WHERE customer_id IS NOT NULL LIMIT 1").rows[0][0]
    got = ex.run(sql_for(measure="revenue", filters=[Filter(field="customer_id", value=cid)])).rows[0][0]
    ref = ex.run(
        "SELECT ROUND(SUM(l.line_amount), 2) FROM fact_invoice_line l JOIN fact_invoice i USING (invoice_no) "
        f"WHERE i.customer_id = '{cid}'"
    ).rows[0][0]
    assert got is not None and got == ref
    assert ex.run(sql_for(measure="orders", filters=[Filter(field="customer_id", value="999999")])).rows[0][0] == 0


@pytest.mark.parametrize(
    "period",
    [
        Period(kind="month", year=2011, month=13),
        Period(kind="quarter", year=2011, quarter=5),
        Period(kind="year"),
        Period(kind="between", start="not-a-date", end="2011-01-01"),
        Period(kind="last_n_days", n=0),
        Period(kind="year", year=99999),
    ],
)
def test_bad_period_raises_a_period_input_error(period):
    with pytest.raises(TemplateInputError) as err:
        render_template(Intent(measure="revenue", period=period), AS_OF)
    assert err.value.field == "period"


def test_injection_in_a_country_filter_stays_inside_the_literal():
    sql = render_template(
        Intent(measure="revenue", filters=[Filter(field="country", value="x' OR '1'='1")]), AS_OF
    )
    assert sql is not None and validate(sql).ok
    assert "'x'' OR ''1''=''1'" in sql


def test_two_dimensions_are_allowed_and_month_is_a_date():
    sql = sql_for(measure="revenue", group_by=["country", "month"])
    assert "date_trunc('month', i.invoice_date)::date AS month" in sql
    assert "GROUP BY" in sql and "ORDER BY country, month" in sql


@pytest.mark.db
def test_template_results_equal_the_hand_written_query_on_the_mini_database(mini_db):
    ex = Executor(settings.test_readonly_database_url)
    got = ex.run(sql_for(measure="revenue", group_by=["country"])).rows
    ref = ex.run(
        "SELECT i.country, ROUND(SUM(l.line_amount), 2) FROM fact_invoice_line l "
        "JOIN fact_invoice i USING (invoice_no) GROUP BY i.country"
    ).rows
    assert results_match_lenient(ref, got)
    orders = ex.run(sql_for(measure="orders")).rows
    ref_orders = ex.run(
        "SELECT COUNT(*) FROM fact_invoice WHERE NOT is_cancellation"
    ).rows
    assert results_match_lenient(ref_orders, orders)


def test_top_n_puts_null_measures_last_and_is_deterministic():
    sql = sql_for(measure="gross_revenue", group_by=["country"], top_n=3)
    assert "ORDER BY gross_revenue DESC NULLS LAST, country" in sql


def test_units_sold_excludes_cancellation_lines():
    sql = sql_for(measure="units_sold")
    assert "SUM(l.quantity) FILTER (WHERE NOT i.is_cancellation)" in sql


@pytest.mark.db
def test_units_sold_excludes_cancellations_on_the_mini_database(mini_db):
    ex = Executor(settings.test_readonly_database_url)
    got = ex.run(sql_for(measure="units_sold", group_by=["product"])).rows
    ref = ex.run(
        "SELECT l.stock_code, p.description, SUM(l.quantity) FROM fact_invoice_line l "
        "JOIN fact_invoice i USING (invoice_no) JOIN dim_product p USING (stock_code) "
        "WHERE NOT i.is_cancellation GROUP BY l.stock_code, p.description"
    ).rows
    assert results_match_lenient(ref, [r for r in got if r[2] is not None])
    all_units = ex.run("SELECT SUM(quantity) FROM fact_invoice_line").rows[0][0]
    kept = ex.run(sql_for(measure="units_sold")).rows[0][0]
    cancelled = ex.run(
        "SELECT SUM(l.quantity) FROM fact_invoice_line l JOIN fact_invoice i USING (invoice_no) "
        "WHERE i.is_cancellation"
    ).rows[0][0]
    assert cancelled is not None and cancelled < 0 and kept == all_units - cancelled
