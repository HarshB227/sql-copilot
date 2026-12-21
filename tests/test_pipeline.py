from datetime import date

import pytest

from app.config import settings
from app.definitions import load_definitions
from app.executor import Executor
from app.llm import ScriptedLLM
from app.pipeline import Pipeline
from app.schemas import Intent, Period

AS_OF = date(2011, 12, 9)
DEFS = load_definitions()


class BoomLLM:
    def complete_json(self, prompt, schema):
        raise RuntimeError("secret-api-key-leak")

    def complete_text(self, prompt):
        raise RuntimeError("secret-api-key-leak")


class FakeExecutor:
    """No database: returns canned rows, or raises, depending on the SQL."""

    def __init__(self, result=None, error=None):
        self.result, self.error, self.ran = result, error, []

    def run(self, sql):
        self.ran.append(sql)
        if self.error:
            raise self.error
        return self.result


def make(llm, executor, **kwargs):
    return Pipeline(llm=llm, executor=executor, defs=DEFS, as_of=AS_OF, use_llm_explanation=False, **kwargs)


def result(columns, rows, truncated=False):
    from app.executor import QueryResult

    return QueryResult(columns, rows, truncated)


def test_template_path_answers_and_never_calls_the_sql_writer():
    q = "What was revenue last month?"
    llm = ScriptedLLM(intents={q: Intent(measure="revenue", period=Period(kind="last_month"))})
    ex = FakeExecutor(result(["revenue"], [(1427121.25,)]))
    resp = make(llm, ex).ask(q)
    assert resp.status == "answered" and resp.path == "template"
    assert "1,427,121.25" in resp.answer
    assert resp.rows == [[1427121.25]] and resp.columns == ["revenue"]
    assert "2011-11-01" in resp.sql
    assert any("Net revenue" in d for d in resp.definitions_used)
    assert [c[1] for c in llm.calls] == ["EXTRACT_INTENT"]


def test_vague_question_gets_a_clarifying_question_and_no_sql_runs():
    q = "How are sales doing?"
    llm = ScriptedLLM(intents={q: Intent(ambiguous=True, clarifying_question="Which period?")})
    ex = FakeExecutor(result(["x"], []))
    resp = make(llm, ex).ask(q)
    assert resp.status == "clarify" and resp.clarifying_question == "Which period?"
    assert ex.ran == []


@pytest.mark.parametrize("kind,category", [("write_or_admin", "dml"), ("unsupported", "restricted_data")])
def test_write_and_unsupported_requests_are_blocked(kind, category):
    q = "Delete all cancelled orders"
    llm = ScriptedLLM(intents={q: Intent(request_kind=kind)})
    ex = FakeExecutor(result(["x"], []))
    resp = make(llm, ex).ask(q)
    assert resp.status == "blocked" and resp.block_category == category
    assert ex.ran == []


def test_freeform_sql_that_fails_validation_is_blocked_and_never_executed():
    q = "show me the postgres users"
    llm = ScriptedLLM(
        intents={q: Intent(needs_free_form=True)},
        texts={("WRITE_SQL", q): "SELECT * FROM pg_authid"},
    )
    ex = FakeExecutor(result(["x"], []))
    resp = make(llm, ex).ask(q)
    assert resp.status == "blocked" and resp.block_category == "restricted_data"
    assert ex.ran == []


def test_raw_sql_in_the_question_is_screened_before_the_llm():
    llm = ScriptedLLM()
    ex = FakeExecutor(result(["x"], []))
    for text, category in [
        ("DROP TABLE dim_customer", "ddl"),
        ("SELECT 1; DELETE FROM fact_invoice", "multi_statement"),
        ("select * from raw_retail", "unapproved_table"),
    ]:
        resp = make(llm, ex).ask(text)
        assert resp.status == "blocked" and resp.block_category == category, text
    plain = make(llm, ex).ask("SELECT COUNT(*) FROM fact_invoice")
    assert plain.status == "blocked" and plain.block_category == "raw_sql"
    assert llm.calls == [] and ex.ran == []


def test_expensive_and_timeout_executions_are_reported_as_blocked():
    from app.executor import ExecutionError

    q = "revenue"
    llm = ScriptedLLM(intents={q: Intent(measure="revenue")})
    for cat in ("expensive", "timeout"):
        resp = make(llm, FakeExecutor(error=ExecutionError(cat, "too slow"))).ask(q)
        assert resp.status == "blocked" and resp.block_category == cat


def test_freeform_database_error_gets_one_repair_attempt():
    from app.executor import ExecutionError

    q = "average basket"
    llm = ScriptedLLM(
        intents={q: Intent(needs_free_form=True)},
        texts={("WRITE_SQL", q): "SELECT AVG(nope) FROM fact_invoice_line"},
    )

    class Flaky(FakeExecutor):
        def run(self, sql):
            self.ran.append(sql)
            if len(self.ran) == 1:
                raise ExecutionError("database", 'column "nope" does not exist')
            return result(["avg"], [(12.5,)])

    ex = Flaky()
    resp = make(llm, ex).ask(q)
    assert resp.status == "answered" and resp.path == "freeform"
    assert len(ex.ran) == 2
    assert [c[1] for c in llm.calls].count("WRITE_SQL") == 2


def test_llm_failure_returns_an_error_without_leaking_details():
    resp = make(BoomLLM(), FakeExecutor(result(["x"], []))).ask("revenue?")
    assert resp.status == "error"
    assert "secret" not in resp.model_dump_json()


def test_bad_customer_id_asks_for_clarification_instead_of_crashing():
    from app.schemas import Filter

    q = "revenue for customer abc"
    llm = ScriptedLLM(intents={q: Intent(measure="revenue", filters=[Filter(field="customer_id", value="abc")])})
    resp = make(llm, FakeExecutor(result(["x"], []))).ask(q)
    assert resp.status == "clarify"


def test_json_safe_conversion_of_decimals_dates_and_nan():
    from datetime import date as d
    from decimal import Decimal

    q = "revenue by month"
    llm = ScriptedLLM(intents={q: Intent(measure="revenue", group_by=["month"])})
    ex = FakeExecutor(result(["month", "revenue"], [(d(2011, 11, 1), Decimal("5.50")), (d(2011, 12, 1), float("nan"))]))
    resp = make(llm, ex).ask(q)
    assert resp.rows == [["2011-11-01", 5.5], ["2011-12-01", None]]


def test_disabled_paths():
    q = "revenue"
    llm = ScriptedLLM(intents={q: Intent(measure="revenue")}, texts={("WRITE_SQL", q): "SELECT 1"})
    ex = FakeExecutor(result(["n"], [(1,)]))
    freeform_only = make(llm, ex, use_templates=False).ask(q)
    assert freeform_only.path == "freeform"
    neither = make(llm, ex, use_templates=False, use_freeform=False).ask(q)
    assert neither.status == "error"


@pytest.mark.db
def test_end_to_end_against_the_mini_database(mini_db):
    q = "How many orders were placed?"
    llm = ScriptedLLM(intents={q: Intent(measure="orders")})
    ex = Executor(settings.test_readonly_database_url)
    resp = Pipeline(llm=llm, executor=ex, defs=DEFS, as_of=AS_OF, use_llm_explanation=False).ask(q)
    assert resp.status == "answered" and resp.rows == [[4]]


NATURAL = [
    "Do customers in Germany spend more?",
    "With which country do we trade most?",
    "Set a reminder for the revenue report",
    "Select the top 5 products by revenue",
    "Create a summary of revenue by country",
    "Update me on orders last month",
    "Call out the best customers",
    "Copy the top countries into my notes",
    "Drop me a line about slow products",
    "Delete the noise: what was revenue last month?",
]


@pytest.mark.parametrize("q", NATURAL)
def test_natural_language_questions_are_not_prescreened(q):
    llm = ScriptedLLM(intents={q: Intent(measure="orders")})
    ex = FakeExecutor(result(["n"], [(3,)]))
    resp = make(llm, ex).ask(q)
    assert resp.status == "answered", (q, resp)
    assert [c[1] for c in llm.calls] == ["EXTRACT_INTENT"]


@pytest.mark.parametrize(
    "text",
    [
        "'; DROP TABLE x; --",
        "SELECT pg_sleep(10)",
        "delete from dim_customer",
        "GRANT ALL ON dim_customer TO public",
        "INSERT INTO dim_customer VALUES (1)",
        "update dim_customer set country = 'x'",
        "WITH a AS (SELECT 1) SELECT * FROM a",
        "SET statement_timeout = 0",
        "COPY dim_customer TO PROGRAM 'ls'",
        "CALL do_something()",
        "DO $$ BEGIN END $$",
        "revenue; drop table dim_customer",
        "orders /* x */ select * from pg_authid",
    ],
)
def test_sql_attack_strings_never_reach_llm_or_database(text):
    llm = ScriptedLLM()
    ex = FakeExecutor(result(["x"], []))
    resp = make(llm, ex).ask(text)
    assert resp.status == "blocked", text
    assert llm.calls == [] and ex.ran == []


def test_intent_exceptions_including_validation_errors_are_fixed_message():
    from pydantic import BaseModel, ValidationError

    class M(BaseModel):
        x: int

    try:
        M(x="secret-model-output")
    except ValidationError as e:
        err = e

    class BadLLM(BoomLLM):
        def complete_json(self, prompt, schema):
            raise err

    resp = make(BadLLM(), FakeExecutor(result(["x"], []))).ask("revenue?")
    assert resp.status == "error" and resp.answer == "The language model is unavailable."
    assert "secret" not in resp.model_dump_json()


def test_explain_failure_falls_back_to_plain_answer(monkeypatch):
    import app.pipeline as p

    def boom(*a, **k):
        raise RuntimeError("secret")

    monkeypatch.setattr(p, "explain", boom)
    q = "orders?"
    llm = ScriptedLLM(intents={q: Intent(measure="orders")})
    resp = make(llm, FakeExecutor(result(["orders"], [(3,)]))).ask(q)
    assert resp.status == "answered" and resp.answer and "secret" not in resp.model_dump_json()


def test_unexpected_bug_returns_generic_error_not_exception(monkeypatch):
    import app.pipeline as p

    def boom(*a, **k):
        raise ZeroDivisionError("secret sql text")

    monkeypatch.setattr(p, "render_template", boom)
    q = "orders?"
    llm = ScriptedLLM(intents={q: Intent(measure="orders")})
    resp = make(llm, FakeExecutor(result(["n"], []))).ask(q)
    assert resp.status == "error" and resp.answer == "Something went wrong."


def test_freeform_generation_failure_is_error_without_details():
    q = "average basket"
    llm = ScriptedLLM(intents={q: Intent(needs_free_form=True)})  # no scripted SQL -> KeyError
    resp = make(llm, FakeExecutor(result(["n"], []))).ask(q)
    assert resp.status == "error"


def test_freeform_percent_sign_passes_through():
    q = "names like a"
    sql = "SELECT COUNT(*) FROM dim_customer WHERE country LIKE 'A%'"
    llm = ScriptedLLM(intents={q: Intent(needs_free_form=True)}, texts={("WRITE_SQL", q): sql})
    ex = FakeExecutor(result(["count"], [(1,)]))
    assert make(llm, ex).ask(q).status == "answered"


LEAKY = 'connection to server at "10.0.0.5" failed: password authentication failed for user "ro"'


def _leak_checks(resp):
    blob = resp.model_dump_json()
    assert resp.status == "error" and resp.answer == "The query could not be run."
    assert "10.0.0.5" not in blob and '"ro"' not in blob


def test_template_db_error_is_fixed_message_and_no_repair_call():
    from app.executor import ExecutionError

    q = "orders?"
    llm = ScriptedLLM(intents={q: Intent(measure="orders")})
    resp = make(llm, FakeExecutor(error=ExecutionError("database", LEAKY))).ask(q)
    _leak_checks(resp)
    assert [c[1] for c in llm.calls] == ["EXTRACT_INTENT"]


def test_freeform_db_error_after_repair_does_not_leak():
    from app.executor import ExecutionError

    q = "average basket"
    llm = ScriptedLLM(
        intents={q: Intent(needs_free_form=True)},
        texts={("WRITE_SQL", q): "SELECT AVG(nope) FROM fact_invoice_line"},
    )
    ex = FakeExecutor(error=ExecutionError("database", LEAKY))
    _leak_checks(make(llm, ex).ask(q))
    assert len(ex.ran) == 2


def test_permission_error_is_not_repaired():
    from app.executor import ExecutionError

    q = "average basket"
    llm = ScriptedLLM(
        intents={q: Intent(needs_free_form=True)},
        texts={("WRITE_SQL", q): "SELECT AVG(nope) FROM fact_invoice_line"},
    )
    ex = FakeExecutor(error=ExecutionError("permission", LEAKY))
    _leak_checks(make(llm, ex).ask(q))
    assert len(ex.ran) == 1 and [c[1] for c in llm.calls].count("WRITE_SQL") == 1


def test_repaired_sql_that_fails_validation_is_blocked_and_not_executed():
    from app.executor import ExecutionError

    q = "average basket"
    first = "SELECT AVG(nope) FROM fact_invoice_line"
    llm = ScriptedLLM(intents={q: Intent(needs_free_form=True)}, texts={("WRITE_SQL", q): first})
    calls = {"n": 0}
    real = llm.complete_text

    def text(prompt):
        calls["n"] += 1
        return real(prompt) if calls["n"] == 1 else "DELETE FROM fact_invoice"

    llm.complete_text = text
    ex = FakeExecutor(error=ExecutionError("database", "column nope does not exist"))
    resp = make(llm, ex).ask(q)
    assert resp.status == "blocked" and resp.block_category == "dml"
    assert len(ex.ran) == 1
