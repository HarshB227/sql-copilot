import psycopg
import pytest

from app.config import settings
from app.executor import ExecutionError, Executor

pytestmark = pytest.mark.db


def make(**kwargs):
    return Executor(settings.test_readonly_database_url, **kwargs)


def test_runs_a_query_and_returns_columns_and_rows(mini_db):
    result = make().run("SELECT COUNT(*) AS n FROM fact_invoice_line")
    assert result.columns == ["n"]
    assert result.rows == [(8,)]
    assert result.truncated is False


def test_row_limit_truncates_and_flags(mini_db):
    result = make(row_limit=3).run("SELECT line_id FROM fact_invoice_line ORDER BY 1")
    assert len(result.rows) == 3
    assert result.truncated is True


def test_timeout_is_enforced_inside_the_session(mini_db):
    with pytest.raises(ExecutionError) as err:
        make(timeout_ms=200).run("SELECT pg_sleep(2)")
    assert err.value.category == "timeout"


def test_cost_guard_blocks_expensive_plans_before_running(mini_db):
    with pytest.raises(ExecutionError) as err:
        make(max_cost=0.01).run("SELECT COUNT(*) FROM fact_invoice_line")
    assert err.value.category == "expensive"


def test_writes_fail_even_if_the_validator_were_bypassed(mini_db):
    # Privilege denial itself is also covered by the role tests in test_transform.py.
    with pytest.raises(ExecutionError) as err:
        make().run("DELETE FROM fact_invoice_line")
    assert err.value.category == "permission"
    assert "permission denied" in err.value.message
    assert make().run("SELECT COUNT(*) FROM fact_invoice_line").rows == [(8,)]


def test_reading_raw_tables_is_denied(mini_db):
    with pytest.raises(ExecutionError) as err:
        make().run("SELECT * FROM public.raw_retail")
    assert err.value.category in ("permission", "database")


def test_percent_signs_in_sql_are_not_treated_as_placeholders(mini_db):
    result = make().run("SELECT COUNT(*) FROM dim_product WHERE description LIKE '%HEART%'")
    assert result.rows == [(1,)]


def test_the_session_cannot_stay_writable(mini_db):
    # The server itself rejects flipping the read-only flag mid-transaction...
    with pytest.raises(ExecutionError) as flip:
        make().run("SELECT set_config('transaction_read_only', 'off', true), 1")
    assert flip.value.category == "database"
    assert "read-write" in flip.value.message
    # ...and even after that attempt, a write still fails on privileges.
    with pytest.raises(ExecutionError) as err:
        make().run("DELETE FROM dim_product")
    assert err.value.category == "permission"
    assert "permission denied" in err.value.message
    assert make().run("SELECT COUNT(*) FROM dim_product").rows[0][0] > 0


def test_connection_failure_is_an_execution_error(mini_db):
    bad = Executor("postgresql+psycopg://copilot_ro:wrong@localhost:5433/copilot_test")
    with pytest.raises(ExecutionError) as err:
        bad.run("SELECT 1")
    assert err.value.category == "database"
    assert not isinstance(err.value, psycopg.Error)
    assert "wrong" not in err.value.message


@pytest.mark.parametrize("kwargs", [{"row_limit": 0}, {"timeout_ms": 0}])
def test_invalid_limits_are_rejected(kwargs):
    with pytest.raises(ValueError):
        make(**kwargs)


def test_localhost_is_normalised_to_ipv4_in_dsn_and_engine():
    from app.db import make_engine, normalize_localhost
    from app.executor import _dsn

    url = "postgresql+psycopg://copilot_ro:p@ss@localhost:5433/copilot"
    assert normalize_localhost(url) == "postgresql+psycopg://copilot_ro:p@ss@127.0.0.1:5433/copilot"
    assert _dsn(url) == "postgresql://copilot_ro:p@ss@127.0.0.1:5433/copilot"
    assert make_engine("postgresql+psycopg://u:pw@localhost:5433/d").url.host == "127.0.0.1"
    other = "postgresql+psycopg://u:localhost@db.example.com:5433/localhost"
    assert normalize_localhost(other) == other  # only the host part is touched
    from app.config import Settings

    for name in ("database_url", "test_database_url", "readonly_database_url", "test_readonly_database_url"):
        assert "localhost" not in Settings.model_fields[name].default  # code defaults use 127.0.0.1
