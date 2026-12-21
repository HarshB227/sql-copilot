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
        pytest.skip(f"test database unavailable: {exc}")
    return engine


from pathlib import Path

MINI = Path(__file__).parent / "fixtures" / "mini_retail.csv"


@pytest.fixture(scope="session")
def mini_raw(test_engine):
    from data.load_raw import load_file

    load_file(MINI, test_engine)
    return test_engine
