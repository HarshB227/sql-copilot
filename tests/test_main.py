from datetime import date

from fastapi.testclient import TestClient

from app.definitions import load_definitions
from app.llm import ScriptedLLM
from app.main import create_app
from app.pipeline import Pipeline
from app.schemas import Intent
from tests.test_pipeline import FakeExecutor, result


def client(llm, executor=None) -> TestClient:
    pipe = Pipeline(
        llm=llm, executor=executor or FakeExecutor(result(["n"], [(3,)])),
        defs=load_definitions(), as_of=date(2011, 12, 9), use_llm_explanation=False,
    )
    return TestClient(create_app(lambda: pipe))


def test_health():
    assert client(ScriptedLLM()).get("/health").json() == {"status": "ok"}


def test_ask_answers_clarifies_and_blocks_with_http_200():
    llm = ScriptedLLM(
        intents={
            "orders?": Intent(measure="orders"),
            "sales?": Intent(ambiguous=True),
            "delete it": Intent(request_kind="write_or_admin"),
        }
    )
    c = client(llm)
    assert c.post("/ask", json={"question": "orders?"}).json()["status"] == "answered"
    assert c.post("/ask", json={"question": "sales?"}).json()["status"] == "clarify"
    blocked = c.post("/ask", json={"question": "delete it"})
    assert blocked.status_code == 200 and blocked.json()["status"] == "blocked"


def test_validation_errors_are_422():
    c = client(ScriptedLLM())
    assert c.post("/ask", json={"question": ""}).status_code == 422
    assert c.post("/ask", json={}).status_code == 422


def test_missing_gemini_key_is_a_clean_503_not_a_stack_trace():
    def broken():
        raise RuntimeError("GEMINI_API_KEY is not set")

    resp = TestClient(create_app(broken)).post("/ask", json={"question": "hi"})
    assert resp.status_code == 503 and "GEMINI_API_KEY" in resp.json()["detail"]
