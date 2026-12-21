import pytest
from sqlalchemy import text

from app.config import settings
from app.db import make_engine

pytestmark = pytest.mark.db


def test_readonly_role_connects_and_is_read_only(test_engine):
    ro = make_engine(settings.test_readonly_database_url)
    with ro.connect() as conn:
        assert conn.execute(text("SHOW default_transaction_read_only")).scalar() == "on"
        assert conn.execute(text("SHOW search_path")).scalar() == "analytics"
        assert conn.execute(text("SHOW statement_timeout")).scalar() == "10s"
