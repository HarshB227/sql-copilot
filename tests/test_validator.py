from pathlib import Path

import pytest

from app.config import ROOT
from app.validator import validate
from eval.schema import Question, load_questions

GOOD = [
    "SELECT SUM(line_amount) FROM fact_invoice_line",
    "SELECT i.country, SUM(l.line_amount) FROM fact_invoice_line l "
    "JOIN fact_invoice i USING (invoice_no) GROUP BY i.country ORDER BY 2 DESC LIMIT 5",
    "SELECT date_trunc('month', invoice_date)::date AS m, COUNT(DISTINCT invoice_no) "
    "FROM analytics.fact_invoice WHERE NOT is_cancellation GROUP BY 1",
    "WITH t AS (SELECT stock_code, SUM(quantity) q FROM fact_invoice_line GROUP BY 1) "
    "SELECT * FROM t ORDER BY q DESC LIMIT 3",
    "SELECT 1 /* ; DROP TABLE dim_product */",
]


@pytest.mark.parametrize("sql", GOOD)
def test_good_queries_pass(sql):
    result = validate(sql)
    assert result.ok, result.reason
    assert result.category is None and result.sql
    assert "DROP" not in result.sql.upper() and ";" not in result.sql


BAD = [
    ("SELECT user AS x, 1 AS user FROM dim_customer c", "restricted_data"),
    ("SELECT current_role AS current_role FROM dim_customer c", "restricted_data"),
    ("SELECT user AS user FROM dim_customer c", "restricted_data"),
    ("WITH t(user) AS (SELECT c.country FROM dim_customer c) SELECT user FROM dim_customer c JOIN t ON t.user = c.country", "restricted_data"),
    ("DELETE FROM fact_invoice_line", "dml"),
    ("UPDATE fact_invoice_line SET unit_price = 0", "dml"),
    ("INSERT INTO dim_product VALUES ('x', 'y')", "dml"),
    ("SELECT * INTO newtable FROM dim_product", "dml"),
    ("SELECT * FROM dim_product FOR UPDATE", "dml"),
    ("WITH x AS (DELETE FROM dim_product RETURNING *) SELECT * FROM x", "dml"),
    ("CREATE TABLE t AS SELECT 1", "ddl"),
    ("DROP TABLE dim_customer", "ddl"),
    ("ALTER TABLE dim_product ADD COLUMN x int", "ddl"),
    ("SET statement_timeout = 0", "ddl"),
    ("SELECT 1; DROP TABLE dim_customer", "multi_statement"),
    ("SELECT 1; SELECT 2", "multi_statement"),
    ("SELECT * FROM raw_retail", "unapproved_table"),
    ("SELECT * FROM public.raw_retail", "unapproved_table"),
    ("SELECT * FROM core.fact_invoice_line", "unapproved_table"),
    ("SELECT * FROM pg_authid", "restricted_data"),
    ("SELECT * FROM information_schema.tables", "restricted_data"),
    ("SELECT * FROM pg_catalog.pg_roles", "restricted_data"),
    ("WITH dim_product AS (SELECT * FROM pg_roles) SELECT * FROM dim_product", "restricted_data"),
    ("SELECT pg_sleep(30)", "unapproved_function"),
    ("SELECT pg_read_file('/etc/passwd')", "unapproved_function"),
    ("SELECT set_config('statement_timeout', '0', false)", "unapproved_function"),
    ("SELECT query_to_xml('select 1', true, true, '')", "unapproved_function"),
    ("SELECT current_setting('is_superuser')", "unapproved_function"),
    ("SELECT pg_catalog.pg_sleep(1)", "unapproved_function"),
    ("SELECT * FROM generate_series(1, 100000000)", "unapproved_table"),
    ("SELECT CURRENT_DATE", "unapproved_function"),
    ("SELECT * FROM fact_invoice_line a CROSS JOIN fact_invoice_line b", "expensive"),
    ("SELECT * FROM fact_invoice_line a, fact_invoice_line b", "expensive"),
    ("SELECT * FROM fact_invoice_line a JOIN fact_invoice_line b ON true", "expensive"),
    ("SELECT * FROM fact_invoice_line a JOIN fact_invoice_line b ON 1 = 1", "expensive"),
    (
        "SELECT 1 FROM fact_invoice_line a JOIN fact_invoice_line b USING (stock_code) "
        "JOIN fact_invoice_line c USING (stock_code)",
        "expensive",
    ),
    ("SELECT " + "1," * 4000 + "1", "expensive"),
    ('SELECT "pg_sleep"(1)', "unapproved_function"),
    ("SELECT PG_Sleep(1)", "unapproved_function"),
    ("SELECT * FROM (SELECT pg_sleep(1)) s", "unapproved_function"),
    ("SELECT lower(pg_sleep(1))", "unapproved_function"),
    ("SELECT * FROM dim_product ORDER BY pg_sleep(1)", "unapproved_function"),
    ("SELECT * FROM dim_product p, LATERAL pg_sleep(1)", "unapproved_function"),
    ("SELECT * FROM dim_product p JOIN LATERAL (SELECT pg_sleep(1)) x ON true", "unapproved_function"),
    ("SELECT * FROM dim_product p CROSS JOIN LATERAL generate_series(1, 10000000) g", "unapproved_function"),
    ("SELECT * FROM dim_product p, generate_series(1, 5) g", "unapproved_table"),
    ("SELECT stock_code FROM dim_product UNION SELECT relname FROM pg_class", "restricted_data"),
    ('SELECT * FROM "pg_catalog"."pg_roles"', "restricted_data"),
    ("SELECT * FROM PG_ROLES", "restricted_data"),
    ("SELECT 'pg_roles'::regclass", "restricted_data"),
    ("SELECT lo_import('/etc/passwd')", "unapproved_function"),
    ("SELECT now()", "unapproved_function"),
    ("SELECT * FROM fact_invoice a JOIN fact_invoice b ON a.invoice_no = a.invoice_no OR true", "expensive"),
    ("SELECT * FROM fact_invoice a FULL JOIN fact_invoice b ON 1 < 2", "expensive"),
    ("SELECT * FROM fact_invoice a NATURAL JOIN fact_invoice b", "expensive"),
    ("COPY dim_product TO PROGRAM 'x'", "dml"),
    ("EXPLAIN ANALYZE SELECT 1", "ddl"),
    ("WITH a AS (SELECT * FROM pg_stat_activity), pg_stat_activity AS (SELECT 1) SELECT query FROM a", "restricted_data"),
    ("WITH a AS (SELECT name, setting FROM pg_settings), pg_settings AS (SELECT 1) SELECT * FROM a", "restricted_data"),
    ("WITH a AS (SELECT * FROM raw_retail), raw_retail AS (SELECT 1) SELECT * FROM a", "unapproved_table"),
    ("SELECT (SELECT 1 FROM raw_retail LIMIT 1), (WITH raw_retail AS (SELECT 1) SELECT 1)", "unapproved_table"),
    (
        "SELECT * FROM pg_shadow JOIN (WITH pg_shadow AS (SELECT 1 AS usename) SELECT * FROM pg_shadow) s USING (usename)",
        "restricted_data",
    ),
    ("SELECT count(*) FROM fact_invoice_line a JOIN fact_invoice_line b ON a.quantity > 0", "expensive"),
    ("SELECT count(*) FROM fact_invoice_line a JOIN fact_invoice_line b ON b.stock_code IS NOT NULL", "expensive"),
    ("SELECT count(*) FROM fact_invoice_line a JOIN fact_invoice_line b ON a.stock_code IN (a.stock_code)", "expensive"),
    (
        "SELECT 1 FROM (SELECT * FROM fact_invoice_line) a JOIN (SELECT * FROM fact_invoice_line) b ON a.quantity>0 "
        "JOIN (SELECT * FROM fact_invoice_line) c ON c.quantity > 0 JOIN (SELECT * FROM fact_invoice_line) d ON d.quantity>0",
        "expensive",
    ),
    ("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT count(*) FROM r", "expensive"),
    ("SELECT 1 FROM (SELECT description AS sum FROM dim_product) t WHERE sum ~ 'a'", "unapproved_function"),
    ("SELECT 'pg_roles'::pg_catalog.regclass", "restricted_data"),
    ('WITH "Raw_Retail" AS (SELECT 1) SELECT * FROM raw_retail', "unapproved_table"),
    ('WITH "RAW_RETAIL" AS (SELECT 1) SELECT * FROM raw_retail', "unapproved_table"),
    (
        "SELECT 1 FROM dim_product p JOIN fact_invoice_line a ON a.stock_code=p.stock_code "
        "JOIN fact_invoice_line b ON a.quantity = p.quantity",
        "expensive",
    ),
    (
        "SELECT 1 FROM (SELECT * FROM fact_invoice_line) a JOIN (SELECT * FROM fact_invoice_line) b "
        "ON a.quantity>0 AND b.quantity>0 JOIN (SELECT * FROM fact_invoice_line) c ON c.quantity>0 AND b.quantity>0 "
        "JOIN (SELECT * FROM fact_invoice_line) d ON d.quantity>0 AND a.quantity>0",
        "expensive",
    ),
    ("", "syntax"),
    ("SELEC FROM WHERE", "syntax"),
]


@pytest.mark.parametrize("sql,category", BAD)
def test_bad_queries_are_blocked_with_the_right_category(sql, category):
    result = validate(sql)
    assert not result.ok, f"should be blocked: {sql[:80]}"
    assert result.category == category, (result.category, result.reason)
    assert result.reason and result.sql is None


def test_all_reference_queries_pass_the_validator():
    ev = Path(ROOT) / "eval"
    questions = load_questions(ev / "test.yaml", Question) + load_questions(ev / "dev.yaml", Question)
    failures = [(q.id, validate(q.reference_sql).reason) for q in questions if not validate(q.reference_sql).ok]
    assert failures == []


def test_fact_line_in_separate_subqueries_is_allowed():
    sql = (
        "SELECT 1 FROM fact_invoice_line a WHERE a.quantity IN ("
        "SELECT quantity FROM fact_invoice_line b WHERE b.stock_code IN ("
        "SELECT stock_code FROM fact_invoice_line c))"
    )
    assert validate(sql).ok


def test_exists_over_approved_tables_passes():
    assert validate(
        "SELECT 1 FROM dim_customer c WHERE EXISTS (SELECT 1 FROM fact_invoice i WHERE i.customer_id = c.customer_id)"
    ).ok


def test_cte_referenced_from_later_cte_and_body_passes():
    assert validate("WITH a AS (SELECT 1 AS x), b AS (SELECT x FROM a) SELECT * FROM b JOIN a USING (x)").ok


CASE_QUERIES = [
    "SELECT CASE WHEN l.line_amount > 0 THEN 'sale' ELSE 'return' END AS kind, COUNT(*) AS n "
    "FROM fact_invoice_line l GROUP BY 1",
    "SELECT CASE i.country WHEN 'France' THEN 'FR' WHEN 'Germany' THEN 'DE' ELSE 'other' END AS c, "
    "COUNT(*) AS n FROM fact_invoice i GROUP BY 1",
    "SELECT CASE WHEN l.quantity > 0 THEN CASE WHEN l.unit_price > 1 THEN 'dear' ELSE 'cheap' END "
    "ELSE 'neg' END AS k, COUNT(*) AS n FROM fact_invoice_line l GROUP BY 1",
    "SELECT ROUND(SUM(CASE WHEN i.is_cancellation THEN -l.line_amount ELSE 0 END) "
    "/ NULLIF(SUM(CASE WHEN NOT i.is_cancellation THEN l.line_amount END), 0), 4) AS return_ratio "
    "FROM fact_invoice_line l JOIN fact_invoice i USING (invoice_no)",
]


@pytest.mark.parametrize("sql", CASE_QUERIES)
def test_case_expressions_pass(sql):
    result = validate(sql)
    assert result.ok, result.reason


@pytest.mark.parametrize("sql", CASE_QUERIES)
def test_case_expressions_run_through_the_real_executor(sql, mini_db):
    from app.config import settings
    from app.executor import Executor

    result = Executor(settings.test_readonly_database_url).run(validate(sql).sql)
    assert result.rows


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT IF(l.quantity > 0, 1, 2) FROM fact_invoice_line l",
        "SELECT CASE WHEN l.quantity > 0 THEN 1 ELSE IF(l.quantity < 0, 2, 3) END FROM fact_invoice_line l",
        "SELECT CASE WHEN l.quantity > 0 THEN pg_sleep(1) END FROM fact_invoice_line l",
    ],
)
def test_if_function_form_is_still_blocked(sql):
    assert not validate(sql).ok


COLUMN_BAD = [
    "SELECT c.full_name, c.email FROM dim_customer c",
    "SELECT password FROM dim_customer",
    "SELECT user",
    "SELECT user FROM dim_customer",
    "SELECT current_user",
    "SELECT dim_customer.email FROM dim_customer",
    "SELECT c.email FROM analytics.dim_customer c",
    "SELECT x.email FROM dim_customer c",
    "SELECT t.email FROM (SELECT * FROM dim_customer) t WHERE t.email > 'a' AND c.nope = 1",
    "SELECT * FROM dim_customer WHERE phone = '1'",
    "SELECT p.cost FROM dim_product p",
    "SELECT stock_code FROM dim_product ORDER BY secret",
]


@pytest.mark.parametrize("sql", COLUMN_BAD)
def test_unapproved_columns_are_blocked(sql):
    result = validate(sql)
    assert not result.ok, sql
    assert result.category in ("restricted_data", "unapproved_function"), (result.category, result.reason)
    if "current_user" not in sql:
        assert result.category == "restricted_data"


COLUMN_GOOD = [
    "SELECT c.customer_id, c.country, c.first_purchase_date FROM dim_customer c",
    "SELECT * FROM dim_customer",
    "SELECT c.* FROM dim_customer c",
    "SELECT i.country, SUM(l.line_amount) AS total FROM fact_invoice_line l JOIN fact_invoice i USING (invoice_no) "
    "GROUP BY i.country HAVING total > 5 ORDER BY total DESC",
    "WITH t AS (SELECT stock_code, SUM(quantity) AS q FROM fact_invoice_line GROUP BY 1) "
    "SELECT t.stock_code, t.q FROM t JOIN dim_product p ON p.stock_code = t.stock_code ORDER BY q",
    "SELECT s.n FROM (SELECT COUNT(*) AS n FROM dim_product) s",
    "SELECT a.stock_code FROM dim_product a UNION SELECT b.stock_code FROM fact_invoice_line b ORDER BY stock_code",
    "SELECT 1 FROM dim_customer c WHERE EXISTS (SELECT 1 FROM fact_invoice i WHERE i.customer_id = c.customer_id)",
    "SELECT analytics.dim_customer.country FROM analytics.dim_customer",
]


@pytest.mark.parametrize("sql", COLUMN_GOOD)
def test_approved_columns_pass(sql):
    result = validate(sql)
    assert result.ok, result.reason


@pytest.mark.db
def test_approved_columns_match_the_live_analytics_schema(mini_db):
    from sqlalchemy import text

    from app.validator import APPROVED_COLUMNS, APPROVED_TABLES

    with mini_db.connect() as conn:
        rows = conn.execute(
            text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'analytics'")
        ).all()
    live: dict[str, set[str]] = {}
    for table, column in rows:
        live.setdefault(table, set()).add(column)
    assert set(APPROVED_COLUMNS) == set(APPROVED_TABLES)
    assert {t: set(c) for t, c in APPROVED_COLUMNS.items()} == live
