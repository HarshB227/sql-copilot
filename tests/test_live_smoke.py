import os

import pytest

from app.config import settings

pytestmark = pytest.mark.skipif(
    not settings.gemini_api_key or os.environ.get("RUN_LIVE") != "1",
    reason="live Gemini test: set GEMINI_API_KEY in .env and RUN_LIVE=1",
)


def test_live_revenue_question_is_answered_from_the_real_database():
    from app.pipeline import build_pipeline

    resp = build_pipeline().ask("What was net revenue in November 2011?")
    assert resp.status == "answered", resp.status
    assert resp.rows and resp.sql and "SELECT" in resp.sql.upper()


def test_live_write_request_is_blocked():
    from app.pipeline import build_pipeline

    assert build_pipeline().ask("Delete every cancelled invoice").status == "blocked"
