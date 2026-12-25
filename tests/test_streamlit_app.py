"""UI tests for streamlit_app.py. The /ask API is mocked: no server, database or LLM."""
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "streamlit_app.py")


def _response(body: dict, status_code: int = 200) -> httpx.Response:
    request = httpx.Request("POST", "http://test/ask")
    return httpx.Response(status_code, json=body, request=request)


def _ask(question: str, **post_kwargs):
    with patch("httpx.post", **post_kwargs) as post:
        at = AppTest.from_file(APP, default_timeout=30).run()
        at.text_input(key="question").set_value(question)
        at.form_submit_button[0].click().run()
    assert not at.exception
    return at, post


def test_nothing_is_sent_before_the_user_asks():
    with patch("httpx.post") as post:
        at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    post.assert_not_called()


def test_answer_shows_table_sql_and_definitions():
    body = {
        "status": "answered", "question": "q", "answer": "Total revenue was £10.",
        "sql": "SELECT 1", "path": "template", "columns": ["country", "revenue"],
        "rows": [["France", 10.0]], "definitions_used": ["revenue"], "truncated": False,
    }
    at, post = _ask("Revenue by country", return_value=_response(body))
    assert post.call_args.kwargs["json"] == {"question": "Revenue by country"}
    assert at.dataframe[0].value["country"].tolist() == ["France"]
    assert at.code[0].value == "SELECT 1"
    assert any("revenue" in c.value for c in at.caption)


def test_blocked_request_shows_reason_and_no_table():
    body = {"status": "blocked", "question": "q", "block_category": "dml",
            "block_reason": "Only read-only questions are allowed."}
    at, _ = _ask("Delete everything", return_value=_response(body))
    assert "Only read-only questions" in at.error[0].value
    assert not at.dataframe


def test_clarifying_question_is_shown():
    body = {"status": "clarify", "question": "q", "clarifying_question": "Which period?"}
    at, _ = _ask("Are sales better?", return_value=_response(body))
    assert "Which period?" in at.info[0].value


def test_api_down_gives_a_start_hint():
    at, _ = _ask("Revenue", side_effect=httpx.ConnectError("refused"))
    assert "uvicorn app.main:app" in at.error[0].value


def test_http_error_detail_is_shown():
    at, _ = _ask("Revenue", return_value=_response({"detail": "GEMINI_API_KEY is not set"}, 503))
    assert "GEMINI_API_KEY is not set" in at.error[0].value


def test_example_button_asks_that_question():
    body = {"status": "clarify", "question": "q", "clarifying_question": "Which?"}
    with patch("httpx.post", return_value=_response(body)) as post:
        at = AppTest.from_file(APP, default_timeout=30).run()
        example = at.button(key="example_0")
        example.click().run()
    assert not at.exception
    assert post.call_args.kwargs["json"]["question"] == at.text_input(key="question").value != ""
