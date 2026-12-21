import os

import pytest
from sqlalchemy import text

from app.config import settings
from app.db import make_engine


@pytest.fixture(scope="session")
def test_engine():
    engine = make_engine(settings.test_database_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # container not running
        if os.environ.get("REQUIRE_DB") == "1":
            pytest.fail(f"test database unavailable: {exc}")
        pytest.skip(f"test database unavailable: {exc}")
    return engine


from pathlib import Path

MINI = Path(__file__).parent / "fixtures" / "mini_retail.csv"


@pytest.fixture(scope="session")
def mini_raw(test_engine):
    from data.load_raw import load_file

    load_file(MINI, test_engine)
    return test_engine


@pytest.fixture(scope="session")
def mini_db(mini_raw):
    from app.config import TRANSFORM_SQL
    from app.db import run_sql_file

    run_sql_file(mini_raw, TRANSFORM_SQL)
    return mini_raw
