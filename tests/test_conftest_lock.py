import psycopg
import pytest

from app.config import settings

pytestmark = pytest.mark.db


def test_the_session_holds_an_advisory_lock_on_the_test_database(mini_db):
    # a second connection cannot take the lock the fixture holds for the whole session
    dsn = settings.test_database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn) as conn:
        (got,) = conn.execute("SELECT pg_try_advisory_lock(7421001)").fetchone()
        assert got is False
