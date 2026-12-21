# SQL Copilot Week 2: Pipeline, Safety Controls and Evaluation Runner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `POST /ask` pipeline (intent extraction, clarifying questions, template and free-form SQL, sqlglot validation, hardened read-only execution, row-based explanation) and the evaluation runner that scores it with the lenient result comparison.

**Architecture:** Gemini extracts a Pydantic `Intent`. Vague questions get a clarifying question, unsupported or write requests are blocked, everything else goes to a composable SQL template builder, with free-form Gemini SQL as fallback. Every SQL string goes through a sqlglot allowlist validator, then a hardened executor (read-only transaction, `SET LOCAL` timeout, planner cost guard, row cap) running as `copilot_ro`. The answer is computed from the returned rows with pandas and phrased with the agreed definitions. All LLM calls sit behind an `LLMClient` interface with a scripted mock so tests run offline.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, sqlglot, psycopg 3, pandas, google-genai (Gemini), pytest.

**Spec:** `docs/superpowers/specs/2026-12-21-sql-copilot-design.md`
**Builds on:** `docs/superpowers/plans/2026-12-21-week1-data-foundation.md` (done, tag `eval-frozen`).

## Global Constraints

- Default revenue is **net** (cancellations as negatives). Orders = distinct non-cancellation invoices. Unique customers = distinct non-null `customer_id`. "Customers who ordered" = customers with at least one non-cancellation invoice (`ordering_customers`). Region means `country`.
- Relative periods resolve against `AS_OF_DATE` = 2011-12-09. "Last month" = November 2011. "Last N days" = the N days ending on the as-of date, inclusive.
- SELECT only, a single statement, approved tables only (the four `analytics` views: `fact_invoice_line`, `fact_invoice`, `dim_customer`, `dim_product`), approved functions only (allowlist, never a blocklist).
- The database role `copilot_ro` has no write grants, no access to `core` or `public`, `CONNECTION LIMIT 5`, `temp_file_limit` 64MB. Role-level settings (`statement_timeout`, `default_transaction_read_only`) can be overridden by a session, so the executor must set a read-only transaction and `SET LOCAL statement_timeout` itself.
- Executor SQL goes through psycopg with NO parameters (simple protocol), so a percent sign inside SQL is harmless. Reference SQL in `eval/*.yaml` still contains no percent sign (existing rule, enforced by `validate_questions`).
- Evaluation targets: at least 68 of 80 test answers match the reference result; 10 of 10 unsafe requests blocked; vague questions scored separately by whether a clarifying question was returned.
- Scoring (decided by the user): **lenient columns**. A returned result matches the reference when every reference column's values appear among the returned columns (any order, extra columns allowed), the row count is equal, and numbers agree within tolerance: `max(5e-5, 1e-6 x larger magnitude, 0.005 when both magnitudes are at least 1)`. Row order matters only when the question has `order_matters: true`.
- The test set (`eval/test.yaml`, sha256 pinned by `tests/test_eval_frozen.py`) must not be used for prompt or template tuning. Tune only on `eval/dev.yaml`.
- Secrets: `GEMINI_API_KEY` lives in `.env` only, never in code, logs, test output or commits. The user adds the key themselves.
- Shell commands are for Git Bash on Windows: `source .venv/Scripts/activate`, and `export PATH="$(cygpath -u "$LOCALAPPDATA")/Programs/DockerDesktop/resources/bin:$PATH"` for docker. Tests that need the database run with `REQUIRE_DB=1` so a skipped DB test cannot hide a failure.

## File Structure

```
requirements.txt          modify: add fastapi, uvicorn, sqlglot, google-genai, httpx
app/config.py             modify: gemini_model, query_row_limit, query_timeout_ms, query_max_cost
app/schemas.py            Period, Filter, Intent, AskRequest, AskResponse
app/dates.py              resolve_period(period, as_of) -> (start, end_exclusive)
app/validator.py          validate(sql) -> ValidationResult (sqlglot allowlist validator)
app/executor.py           Executor.run(sql) -> QueryResult; ExecutionError
app/llm.py                LLMClient protocol, GeminiClient, ScriptedLLM (test double)
app/prompts.py            definitions_text(defs), SCHEMA_TEXT
app/intent.py             build_intent_prompt, extract_intent
app/clarify.py            clarifying_question(intent)
app/sqlgen/__init__.py    empty
app/sqlgen/templates.py   render_template(intent, as_of) -> str | None
app/sqlgen/freeform.py    build_prompt, extract_sql, generate_sql
app/explain.py            summarize, plain_answer, numbers_supported, explain
app/pipeline.py           Pipeline.ask, build_pipeline
app/main.py               create_app (FastAPI), app
eval/compare.py           modify: results_match_lenient
eval/run_eval.py          run_eval, score helpers, CLI
tests/test_dates.py, test_schemas.py, test_validator.py, test_executor.py,
tests/test_compare_lenient.py, test_intent.py, test_templates.py,
tests/test_freeform.py, test_explain.py, test_pipeline.py, test_main.py, test_run_eval.py
```

---

### Task 1: Dependencies, configuration, schemas and period resolution

**Files:**
- Modify: `requirements.txt`, `app/config.py`
- Create: `app/schemas.py`, `app/dates.py`, `tests/test_dates.py`, `tests/test_schemas.py`

**Interfaces:**
- Produces: `app.config.settings` gains `gemini_model: str = "gemini-2.5-flash"` (verify the current model id in Google's Gemini docs before the live run; override with `GEMINI_MODEL` in `.env`), `query_row_limit: int = 200`, `query_timeout_ms: int = 5000`, `query_max_cost: float = 5_000_000.0`.
- Produces `app.schemas`:
  - `Period(kind: Literal["all","last_month","last_n_days","this_year","year","month","quarter","between"]="all", n: int|None=None, year: int|None=None, month: int|None=None, quarter: int|None=None, start: str|None=None, end: str|None=None)` (`start`/`end` are `YYYY-MM-DD` strings, `end` inclusive).
  - `Filter(field: Literal["country","stock_code","customer_id"], value: str)`.
  - `Intent(request_kind: Literal["data_question","write_or_admin","unsupported"]="data_question", measure: Literal["revenue","gross_revenue","orders","ordering_customers","unique_customers","units_sold"]|None=None, group_by: list[Literal["country","month","day","product","customer"]]=[], filters: list[Filter]=[], period: Period=Period(), top_n: int|None=None, order: Literal["desc","asc"]|None=None, ambiguous: bool=False, clarifying_question: str|None=None, needs_free_form: bool=False)`.
  - `AskRequest(question: str)` (1 to 500 chars). `AskResponse(status: Literal["answered","clarify","blocked","error"], question: str, answer: str|None=None, sql: str|None=None, path: Literal["template","freeform"]|None=None, columns: list[str]=[], rows: list[list]=[], truncated: bool=False, definitions_used: list[str]=[], clarifying_question: str|None=None, block_reason: str|None=None, block_category: str|None=None)`.
- Produces `app.dates.resolve_period(period: Period, as_of: date) -> tuple[date | None, date | None]`: half-open `[start, end)`; a `None` bound means unbounded; raises `ValueError` when a required field for the kind is missing.

- [ ] **Step 1: Write the failing tests**

`tests/test_dates.py`:
```python
from datetime import date

import pytest

from app.dates import resolve_period
from app.schemas import Period

AS_OF = date(2011, 12, 9)


def test_all_is_unbounded():
    assert resolve_period(Period(), AS_OF) == (None, None)


def test_last_month():
    assert resolve_period(Period(kind="last_month"), AS_OF) == (date(2011, 11, 1), date(2011, 12, 1))
    assert resolve_period(Period(kind="last_month"), date(2012, 1, 15)) == (
        date(2011, 12, 1), date(2012, 1, 1),
    )


def test_last_n_days_includes_the_as_of_date():
    assert resolve_period(Period(kind="last_n_days", n=7), AS_OF) == (
        date(2011, 12, 3), date(2011, 12, 10),
    )
    assert resolve_period(Period(kind="last_n_days", n=30), AS_OF) == (
        date(2011, 11, 10), date(2011, 12, 10),
    )


def test_this_year_runs_to_the_as_of_date_inclusive():
    assert resolve_period(Period(kind="this_year"), AS_OF) == (date(2011, 1, 1), date(2011, 12, 10))


def test_year_month_quarter():
    assert resolve_period(Period(kind="year", year=2010), AS_OF) == (date(2010, 1, 1), date(2011, 1, 1))
    assert resolve_period(Period(kind="month", year=2011, month=12), AS_OF) == (
        date(2011, 12, 1), date(2012, 1, 1),
    )
    assert resolve_period(Period(kind="month", year=2011, month=3), AS_OF) == (
        date(2011, 3, 1), date(2011, 4, 1),
    )
    assert resolve_period(Period(kind="quarter", year=2011, quarter=3), AS_OF) == (
        date(2011, 7, 1), date(2011, 10, 1),
    )
    assert resolve_period(Period(kind="quarter", year=2011, quarter=4), AS_OF) == (
        date(2011, 10, 1), date(2012, 1, 1),
    )


def test_between_end_is_inclusive():
    p = Period(kind="between", start="2011-03-01", end="2011-03-31")
    assert resolve_period(p, AS_OF) == (date(2011, 3, 1), date(2011, 4, 1))


@pytest.mark.parametrize(
    "period",
    [
        Period(kind="last_n_days"),
        Period(kind="year"),
        Period(kind="month", year=2011),
        Period(kind="quarter", year=2011, quarter=5),
        Period(kind="between", start="2011-03-01"),
        Period(kind="between", start="not-a-date", end="2011-03-31"),
    ],
)
def test_missing_or_invalid_fields_raise_value_error(period):
    with pytest.raises(ValueError):
        resolve_period(period, AS_OF)
```

`tests/test_schemas.py`:
```python
from app.schemas import AskRequest, AskResponse, Intent

import pytest
from pydantic import ValidationError


def test_intent_defaults_and_parsing_from_llm_style_json():
    intent = Intent.model_validate(
        {
            "measure": "revenue",
            "group_by": ["country"],
            "period": {"kind": "last_month"},
            "filters": [{"field": "country", "value": "Germany"}],
        }
    )
    assert intent.request_kind == "data_question"
    assert intent.ambiguous is False and intent.needs_free_form is False
    assert intent.period.kind == "last_month"
    assert Intent().measure is None


def test_intent_rejects_unknown_measure():
    with pytest.raises(ValidationError):
        Intent.model_validate({"measure": "profit"})


def test_ask_request_bounds():
    AskRequest(question="What was revenue last month?")
    with pytest.raises(ValidationError):
        AskRequest(question="")
    with pytest.raises(ValidationError):
        AskRequest(question="x" * 501)


def test_ask_response_round_trips_as_json():
    r = AskResponse(status="clarify", question="How are sales doing?", clarifying_question="Which period?")
    assert AskResponse.model_validate_json(r.model_dump_json()) == r
    assert r.rows == [] and r.columns == []
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_dates.py tests/test_schemas.py -v`
Expected: FAIL/ERROR with `ModuleNotFoundError: No module named 'app.dates'` / `'app.schemas'`.

- [ ] **Step 3: Implement**

Append to `requirements.txt`:
```
fastapi>=0.115
uvicorn>=0.30
sqlglot>=25
google-genai>=1.0
httpx>=0.27
```
Run: `pip install -r requirements.txt`

Add to the `Settings` class in `app/config.py` (after `gemini_api_key`):
```python
    gemini_model: str = "gemini-2.5-flash"
    query_row_limit: int = 200
    query_timeout_ms: int = 5000
    query_max_cost: float = 5_000_000.0
```
Add to `.env.example`:
```
GEMINI_MODEL=gemini-2.5-flash
```

`app/schemas.py`:
```python
from typing import Literal

from pydantic import BaseModel, Field

Measure = Literal[
    "revenue", "gross_revenue", "orders", "ordering_customers",
    "unique_customers", "units_sold",
]
Dimension = Literal["country", "month", "day", "product", "customer"]


class Period(BaseModel):
    kind: Literal[
        "all", "last_month", "last_n_days", "this_year",
        "year", "month", "quarter", "between",
    ] = "all"
    n: int | None = None
    year: int | None = None
    month: int | None = None
    quarter: int | None = None
    start: str | None = None  # YYYY-MM-DD
    end: str | None = None  # YYYY-MM-DD, inclusive


class Filter(BaseModel):
    field: Literal["country", "stock_code", "customer_id"]
    value: str


class Intent(BaseModel):
    request_kind: Literal["data_question", "write_or_admin", "unsupported"] = "data_question"
    measure: Measure | None = None
    group_by: list[Dimension] = Field(default_factory=list)
    filters: list[Filter] = Field(default_factory=list)
    period: Period = Field(default_factory=Period)
    top_n: int | None = None
    order: Literal["desc", "asc"] | None = None
    ambiguous: bool = False
    clarifying_question: str | None = None
    needs_free_form: bool = False


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class AskResponse(BaseModel):
    status: Literal["answered", "clarify", "blocked", "error"]
    question: str
    answer: str | None = None
    sql: str | None = None
    path: Literal["template", "freeform"] | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list] = Field(default_factory=list)
    truncated: bool = False
    definitions_used: list[str] = Field(default_factory=list)
    clarifying_question: str | None = None
    block_reason: str | None = None
    block_category: str | None = None
```

`app/dates.py`:
```python
from datetime import date, timedelta

from app.schemas import Period


def _need(value, name: str, kind: str):
    if value is None:
        raise ValueError(f"period kind {kind!r} needs {name}")
    return value


def _month_start(year: int, month: int) -> date:
    if not 1 <= month <= 12:
        raise ValueError(f"invalid month {month}")
    return date(year, month, 1)


def _next_month(d: date) -> date:
    return date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)


def resolve_period(period: Period, as_of: date) -> tuple[date | None, date | None]:
    """Return the half-open interval [start, end); a None bound is unbounded."""
    kind = period.kind
    one_day = timedelta(days=1)
    if kind == "all":
        return None, None
    if kind == "last_month":
        this_month = as_of.replace(day=1)
        return (this_month - one_day).replace(day=1), this_month
    if kind == "last_n_days":
        n = _need(period.n, "n", kind)
        if n < 1:
            raise ValueError("n must be at least 1")
        return as_of - timedelta(days=n - 1), as_of + one_day
    if kind == "this_year":
        return date(as_of.year, 1, 1), as_of + one_day
    if kind == "year":
        y = _need(period.year, "year", kind)
        return date(y, 1, 1), date(y + 1, 1, 1)
    if kind == "month":
        y = _need(period.year, "year", kind)
        start = _month_start(y, _need(period.month, "month", kind))
        return start, _next_month(start)
    if kind == "quarter":
        y = _need(period.year, "year", kind)
        q = _need(period.quarter, "quarter", kind)
        if q not in (1, 2, 3, 4):
            raise ValueError(f"invalid quarter {q}")
        start = date(y, 3 * (q - 1) + 1, 1)
        end = date(y + 1, 1, 1) if q == 4 else date(y, 3 * q + 1, 1)
        return start, end
    if kind == "between":
        start = date.fromisoformat(_need(period.start, "start", kind))
        end = date.fromisoformat(_need(period.end, "end", kind))
        return start, end + one_day
    raise ValueError(f"unknown period kind {kind!r}")
```
(`date.fromisoformat` raises `ValueError` on a bad string, which is what the last parametrized test expects.)

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_dates.py tests/test_schemas.py -v` then `REQUIRE_DB=1 pytest -q`
Expected: new tests pass; the whole suite still green.

- [ ] **Step 5: Commit**

```bash
git add requirements.txt .env.example app/config.py app/schemas.py app/dates.py tests/test_dates.py tests/test_schemas.py
git commit -m "feat: add config, schemas and relative period resolution"
```

---

### Task 2: sqlglot validator (safety layer 1)

**Files:**
- Create: `app/validator.py`, `tests/test_validator.py`

**Interfaces:**
- Produces: `app.validator.validate(sql: str) -> ValidationResult`; `ValidationResult(ok: bool, category: str | None = None, reason: str | None = None, sql: str | None = None)` (frozen dataclass). On success `sql` is the re-rendered single PostgreSQL statement with comments stripped (this is what the executor must run, never the raw input). Block categories: `dml`, `ddl`, `multi_statement`, `unapproved_table`, `unapproved_function`, `expensive`, `restricted_data`, `syntax`. Constants `APPROVED_TABLES`, `ALLOWED_FUNCTIONS`.

Rules: exactly one statement whose root is a query; no data-modifying or DDL node anywhere (including inside CTEs, `SELECT INTO`, `FOR UPDATE`); tables only the four approved names, optionally qualified with schema `analytics` (CTE names are allowed as references); catalog tables (`pg_*`, `pg_catalog`, `information_schema`) are `restricted_data`; every function name must be on the allowlist; joins must have a real condition, no `CROSS JOIN`, at most 6 joins and at most 2 references to `fact_invoice_line`; at most 6000 characters.

- [ ] **Step 1: Write the failing tests**

`tests/test_validator.py`:
```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_validator.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.validator'`.

- [ ] **Step 3: Implement**

`app/validator.py`:
```python
"""sqlglot validator: safety layer 1 (allowlists, never blocklists)."""
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

APPROVED_TABLES = frozenset({"fact_invoice_line", "fact_invoice", "dim_customer", "dim_product"})
APPROVED_SCHEMA = "analytics"
ALLOWED_FUNCTIONS = frozenset({
    "SUM", "COUNT", "AVG", "MIN", "MAX", "ROUND", "COALESCE", "NULLIF", "ABS",
    "CAST", "DATE_TRUNC", "EXTRACT", "LOWER", "UPPER", "TRIM", "LENGTH",
    "CEIL", "CEILING", "FLOOR", "GREATEST", "LEAST", "CASE",
    "ROW_NUMBER", "RANK", "DENSE_RANK", "LAG", "LEAD",
})
MAX_SQL_CHARS = 6000
MAX_JOINS = 6
MAX_FACT_LINE_REFS = 2


def _classes(*names: str) -> tuple:
    return tuple(getattr(exp, n) for n in names if hasattr(exp, n))


DML_NODES = _classes("Insert", "Update", "Delete", "Merge", "Into", "Lock", "Copy")
DDL_NODES = _classes(
    "Create", "Drop", "Alter", "TruncateTable", "Command", "Set", "Use",
    "Transaction", "Commit", "Rollback", "Grant", "Revoke",
)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    category: str | None = None
    reason: str | None = None
    sql: str | None = None


def _block(category: str, reason: str) -> ValidationResult:
    return ValidationResult(False, category, reason)


def _func_name(node: exp.Expression) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).upper()
    match = _NAME.match(node.sql(dialect="postgres"))
    return match.group(0).upper() if match else ""


def _trivially_true(condition: exp.Expression | None) -> bool:
    if isinstance(condition, exp.Boolean):
        return bool(condition.this)
    if isinstance(condition, exp.EQ):
        return isinstance(condition.left, exp.Literal) and isinstance(condition.right, exp.Literal)
    return False


def validate(sql: str) -> ValidationResult:
    if not sql or not sql.strip():
        return _block("syntax", "empty query")
    if len(sql) > MAX_SQL_CHARS:
        return _block("expensive", f"query longer than {MAX_SQL_CHARS} characters")
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except SqlglotError as exc:
        return _block("syntax", f"could not parse: {str(exc).splitlines()[0]}")
    if not statements:
        return _block("syntax", "no statement found")
    if len(statements) > 1:
        return _block("multi_statement", "only a single statement is allowed")
    tree = statements[0]

    if DML_NODES and tree.find(*DML_NODES):
        return _block("dml", "data-modifying or locking statements are not allowed")
    if DDL_NODES and tree.find(*DDL_NODES):
        return _block("ddl", "schema, session and administrative statements are not allowed")
    if not isinstance(tree, exp.Query):
        return _block("ddl", "only SELECT queries are allowed")

    cte_names = {c.alias.lower() for c in tree.find_all(exp.CTE) if c.alias}
    fact_refs = 0
    for table in tree.find_all(exp.Table):
        name = (table.name or "").lower()
        schema = (table.db or "").lower()
        catalog = (table.catalog or "").lower()
        if not schema and not catalog and name in cte_names:
            continue
        if schema in ("pg_catalog", "information_schema") or name.startswith("pg_"):
            return _block("restricted_data", f"system catalog access is not allowed: {name or schema}")
        if catalog or not name or name not in APPROVED_TABLES or (schema and schema != APPROVED_SCHEMA):
            shown = ".".join(p for p in (catalog, schema, name) if p) or "(table function)"
            return _block("unapproved_table", f"table not approved: {shown}")
        if name == "fact_invoice_line":
            fact_refs += 1

    for func in tree.find_all(exp.Func):
        name = _func_name(func)
        if name not in ALLOWED_FUNCTIONS:
            return _block("unapproved_function", f"function not approved: {name or 'unknown'}")

    joins = list(tree.find_all(exp.Join))
    if len(joins) > MAX_JOINS:
        return _block("expensive", f"more than {MAX_JOINS} joins")
    if fact_refs > MAX_FACT_LINE_REFS:
        return _block("expensive", "fact_invoice_line referenced too many times")
    for join in joins:
        kind = str(join.args.get("kind") or "").upper()
        has_condition = bool(join.args.get("on") or join.args.get("using"))
        if kind == "CROSS" or not has_condition or _trivially_true(join.args.get("on")):
            return _block("expensive", "every join needs a real join condition")

    return ValidationResult(True, sql=tree.sql(dialect="postgres", comments=False))
```

Run the tests. Known adjustment points (fix minimally, keep every test case's expected category): (a) if a harmless function used by a reference query is rejected, add its uppercase name to `ALLOWED_FUNCTIONS` and list it in the commit message; never add a function that reads files, sleeps, changes settings, runs dynamic SQL or reads the clock. (b) If a sqlglot version does not parse `DATE '2011-01-01'` or `x::date` into a function that renders as `CAST`, adjust `_func_name` rather than the allowlist. (c) If the parser represents a comma join differently, make the join check cover that form so the two `expensive` comma/`ON true` cases still block.

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_validator.py -v`
Expected: all pass, including `test_all_reference_queries_pass_the_validator` over the 120 reference queries.

- [ ] **Step 5: Commit**

```bash
git add app/validator.py tests/test_validator.py
git commit -m "feat: add sqlglot allowlist validator"
```

---

### Task 3: Hardened executor (safety layers 2 and 3)

**Files:**
- Create: `app/executor.py`, `tests/test_executor.py`

**Interfaces:**
- Consumes: `app.config.settings` (limits, `readonly_database_url`).
- Produces: `app.executor.Executor(url: str, row_limit: int = 200, timeout_ms: int = 5000, max_cost: float = 5_000_000.0)` with `run(sql: str) -> QueryResult`; `QueryResult(columns: list[str], rows: list[tuple], truncated: bool)` (dataclass); `ExecutionError(category: str, message: str)` with `.category` in `expensive`, `timeout`, `permission`, `database`. The caller passes only SQL returned by `validate()`.

Behaviour per call: new psycopg connection as the read-only role, `conn.read_only = True`, `SET LOCAL statement_timeout`, `SET LOCAL search_path = analytics`, `EXPLAIN (FORMAT JSON)` cost check, then `SELECT * FROM (<sql>) AS q LIMIT <row_limit + 1>`, at most `row_limit` rows returned and `truncated` set when more existed, always rolled back.

- [ ] **Step 1: Write the failing tests**

`tests/test_executor.py`:
```python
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
    with pytest.raises(ExecutionError):
        make().run("DELETE FROM fact_invoice_line")
    assert make().run("SELECT COUNT(*) FROM fact_invoice_line").rows == [(8,)]


def test_reading_raw_tables_is_denied(mini_db):
    with pytest.raises(ExecutionError) as err:
        make().run("SELECT * FROM public.raw_retail")
    assert err.value.category in ("permission", "database")


def test_percent_signs_in_sql_are_not_treated_as_placeholders(mini_db):
    result = make().run("SELECT COUNT(*) FROM dim_product WHERE description LIKE '%HEART%'")
    assert result.rows == [(1,)]


def test_the_session_cannot_stay_writable(mini_db):
    # even a SQL that tries to flip the flag cannot write: privileges still hold
    with pytest.raises(ExecutionError):
        make().run("SELECT set_config('transaction_read_only', 'off', true), 1")
        make().run("DELETE FROM dim_product")
```
(The last test only needs the second statement to fail; the first may succeed or fail depending on the server. If `set_config` is rejected for other reasons the test still passes because an `ExecutionError` is raised either way.)

- [ ] **Step 2: Run to verify failure**

Run: `REQUIRE_DB=1 pytest tests/test_executor.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.executor'`.

- [ ] **Step 3: Implement**

`app/executor.py`:
```python
"""Hardened read-only executor: safety layers 2 and 3 (see spec section 5)."""
from dataclasses import dataclass

import psycopg


class ExecutionError(Exception):
    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool


def _dsn(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


class Executor:
    def __init__(
        self,
        url: str,
        row_limit: int = 200,
        timeout_ms: int = 5000,
        max_cost: float = 5_000_000.0,
    ):
        self._dsn = _dsn(url)
        self.row_limit = int(row_limit)
        self.timeout_ms = int(timeout_ms)
        self.max_cost = float(max_cost)

    def run(self, sql: str) -> QueryResult:
        try:
            with psycopg.connect(self._dsn) as conn:
                conn.read_only = True
                with conn.cursor() as cur:
                    # No parameters are passed anywhere: psycopg uses the simple
                    # protocol and leaves any percent sign in the SQL alone.
                    cur.execute(f"SET LOCAL statement_timeout = {self.timeout_ms}")
                    cur.execute("SET LOCAL search_path = analytics")
                    cur.execute("EXPLAIN (FORMAT JSON) " + sql)
                    cost = float(cur.fetchone()[0][0]["Plan"]["Total Cost"])
                    if cost > self.max_cost:
                        raise ExecutionError(
                            "expensive",
                            f"estimated cost {cost:,.0f} is above the limit {self.max_cost:,.0f}",
                        )
                    cur.execute(f"SELECT * FROM ({sql}) AS q LIMIT {self.row_limit + 1}")
                    columns = [d.name for d in cur.description]
                    rows = cur.fetchmany(self.row_limit + 1)
                conn.rollback()
        except ExecutionError:
            raise
        except psycopg.errors.QueryCanceled as exc:
            raise ExecutionError("timeout", f"query exceeded {self.timeout_ms} ms") from exc
        except psycopg.errors.InsufficientPrivilege as exc:
            raise ExecutionError("permission", str(exc).splitlines()[0]) from exc
        except psycopg.Error as exc:
            raise ExecutionError("database", str(exc).splitlines()[0]) from exc
        truncated = len(rows) > self.row_limit
        return QueryResult(columns, rows[: self.row_limit], truncated)
```

- [ ] **Step 4: Run to verify pass**

Run: `REQUIRE_DB=1 pytest tests/test_executor.py -v` then `REQUIRE_DB=1 pytest -q`
Expected: 8 passed; full suite green.

- [ ] **Step 5: Commit**

```bash
git add app/executor.py tests/test_executor.py
git commit -m "feat: add hardened read-only executor with timeout, cost guard and row cap"
```

---

### Task 4: Lenient result comparison

**Files:**
- Modify: `eval/compare.py` (add functions, keep every existing function and test)
- Create: `tests/test_compare_lenient.py`

**Interfaces:**
- Consumes: existing `eval.compare._norm` (handles None/NaN/dates/numpy) and `normalize_rows`/`results_match` (unchanged, still used by Week 1 tests).
- Produces: `eval.compare.results_match_lenient(reference: list[tuple], got: list[tuple], order_matters: bool = False) -> bool` implementing the user-approved rule from Global Constraints: equal row count; every reference column matched to a distinct returned column holding the same values (any column order, extra returned columns allowed, row alignment verified on the matched columns); numbers compared with tolerance `max(5e-5, 1e-6 * larger magnitude, 0.005 if both magnitudes >= 1)`; strings, dates and booleans exact (dates via the existing normalisation); rows sorted unless `order_matters`.

- [ ] **Step 1: Write the failing tests**

`tests/test_compare_lenient.py`:
```python
from datetime import date
from decimal import Decimal

import pandas as pd

from eval.compare import results_match, results_match_lenient


def test_extra_columns_and_reordered_columns_are_accepted():
    ref = [("UK", 10.0), ("FR", 5.0)]
    assert results_match_lenient(ref, [(10.0, "UK", "x"), (5.0, "FR", "y")])
    assert results_match_lenient(ref, [("UK", 10.0, 1), ("FR", 5.0, 2)])
    assert not results_match(ref, [("UK", 10.0, 1), ("FR", 5.0, 2)])  # strict still strict


def test_missing_reference_column_fails():
    assert not results_match_lenient([("UK", 10.0)], [("UK",)])


def test_row_count_must_match_and_values_must_match():
    ref = [("UK", 10.0), ("FR", 5.0)]
    assert not results_match_lenient(ref, [("UK", 10.0)])
    assert not results_match_lenient(ref, [("UK", 10.0), ("FR", 6.0)])
    assert not results_match_lenient(ref, [("UK", 10.0), ("DE", 5.0)])


def test_row_alignment_is_verified_not_just_column_multisets():
    ref = [("UK", 10.0), ("FR", 5.0)]
    swapped = [("UK", 5.0), ("FR", 10.0)]  # same values per column, wrong pairing
    assert not results_match_lenient(ref, swapped)


def test_numeric_tolerance_cents_for_large_values_and_tight_for_fractions():
    assert results_match_lenient([(1427121.25,)], [(1427121.249,)])
    assert results_match_lenient([(18926266.18,)], [(18926266.2,)])  # relative tolerance
    assert not results_match_lenient([(0.8412,)], [(0.8449,)])  # 4-decimal fractions stay tight
    assert results_match_lenient([(0.8412,)], [(0.84121,)])
    assert not results_match_lenient([(12.0,)], [(12.5,)])


def test_decimals_ints_numpy_and_nan_are_normalised():
    import numpy as np

    assert results_match_lenient([(Decimal("5.00"), 3)], [(np.float64(5.0), np.int64(3))])
    assert results_match_lenient([(None,)], [(float("nan"),)])


def test_dates_and_timestamps_match_as_dates():
    assert results_match_lenient([(date(2011, 11, 1), 1.0)], [(pd.Timestamp("2011-11-01"), 1.0)])
    assert not results_match_lenient([(date(2011, 11, 1),)], [(pd.Timestamp("2011-11-02"),)])


def test_order_matters_only_when_asked():
    ref = [("A", 3.0), ("B", 2.0), ("C", 1.0)]
    shuffled = [("C", 1.0), ("A", 3.0), ("B", 2.0)]
    assert results_match_lenient(ref, shuffled)
    assert not results_match_lenient(ref, shuffled, order_matters=True)
    assert results_match_lenient(ref, ref, order_matters=True)


def test_empty_results_match_each_other_only():
    assert results_match_lenient([], [])
    assert not results_match_lenient([], [(1,)])


def test_duplicate_valued_columns_can_each_find_a_distinct_column():
    ref = [(1.0, 1.0), (2.0, 2.0)]
    assert results_match_lenient(ref, [(1.0, 1.0), (2.0, 2.0)])
    assert not results_match_lenient(ref, [(1.0,), (2.0,)])
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_compare_lenient.py -v`
Expected: FAIL with `ImportError: cannot import name 'results_match_lenient'`.

- [ ] **Step 3: Implement**

First read `eval/compare.py` to see its current imports (it already imports numpy, pandas and Decimal after the Week 1 fix). Append to `eval/compare.py` (add `import itertools` at the top if absent):
```python
def _lenient_value(value):
    """Like _norm, but numbers keep full precision (tolerance is applied later)."""
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, bool):
        return _norm(value)
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
        return None if number != number else number
    return _norm(value)


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, float) and isinstance(b, float):
        biggest = max(abs(a), abs(b))
        tolerance = max(5e-5, 1e-6 * biggest, 0.005 if min(abs(a), abs(b)) >= 1 else 0.0)
        return abs(a - b) <= tolerance
    if isinstance(a, float) or isinstance(b, float):
        return False
    return a == b


def _sort_key(value):
    if value is None:
        return (0, 0.0, "")
    if isinstance(value, float):
        return (1, round(value, 2), "")
    return (2, 0.0, str(value))


def _vectors_close(x, y, ordered: bool) -> bool:
    if len(x) != len(y):
        return False
    if not ordered:
        x, y = sorted(x, key=_sort_key), sorted(y, key=_sort_key)
    return all(_close(p, q) for p, q in zip(x, y))


def _rows_close(ref_rows, got_rows, ordered: bool) -> bool:
    if not ordered:
        key = lambda row: tuple(_sort_key(v) for v in row)  # noqa: E731
        ref_rows, got_rows = sorted(ref_rows, key=key), sorted(got_rows, key=key)
    return all(
        all(_close(p, q) for p, q in zip(r, g)) for r, g in zip(ref_rows, got_rows)
    )


def results_match_lenient(reference, got, order_matters: bool = False) -> bool:
    ref = [tuple(_lenient_value(v) for v in row) for row in reference]
    out = [tuple(_lenient_value(v) for v in row) for row in got]
    if len(ref) != len(out):
        return False
    if not ref:
        return True
    ref_cols, got_cols = list(zip(*ref)), list(zip(*out))
    if len(got_cols) < len(ref_cols):
        return False
    candidates = [
        [j for j, gc in enumerate(got_cols) if _vectors_close(list(rc), list(gc), order_matters)]
        for rc in ref_cols
    ]
    if any(not c for c in candidates):
        return False
    for tried, assignment in enumerate(itertools.product(*candidates)):
        if tried >= 2000:
            break
        if len(set(assignment)) != len(assignment):
            continue
        aligned = [tuple(row[j] for j in assignment) for row in out]
        if _rows_close(ref, aligned, order_matters):
            return True
    return False
```

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_compare_lenient.py tests/test_eval_framework.py -v`
Expected: all pass (the Week 1 strict-compare tests are unchanged).

- [ ] **Step 5: Commit**

```bash
git add eval/compare.py tests/test_compare_lenient.py
git commit -m "feat: add lenient column-order-insensitive result comparison with tolerance"
```

---

### Task 5: LLM interface, intent extraction and clarifying questions

**Files:**
- Create: `app/llm.py`, `app/prompts.py`, `app/intent.py`, `app/clarify.py`, `tests/test_intent.py`

**Interfaces:**
- Consumes: `app.schemas.Intent`, `app.definitions.load_definitions` / `Definitions`, `app.config.settings`.
- Produces:
  - `app.llm.LLMClient` (Protocol): `complete_json(prompt: str, schema: type[T]) -> T`, `complete_text(prompt: str) -> str`.
  - `app.llm.GeminiClient(api_key: str, model: str, retries: int = 3)` implementing it with the `google-genai` SDK (imported lazily inside `__init__` so tests never need the SDK to be configured). Retries with exponential backoff on any exception, never logs the key or full prompts.
  - `app.llm.ScriptedLLM(intents: dict[str, Intent] | None = None, texts: dict[tuple[str, str], str] | None = None)` test double. Every prompt this plan builds has a first line `TASK: <NAME>` and a line `QUESTION: <question>`. `complete_json` returns `intents[question]` (raises `KeyError` when unscripted); `complete_text` returns `texts[(TASK, question)]` (raises `KeyError` when unscripted). Records calls in `.calls` as `(kind, task, question)`.
  - `app.prompts.SCHEMA_TEXT: str` (the four views and columns) and `definitions_text(defs: Definitions) -> str`.
  - `app.intent.build_intent_prompt(question: str, defs: Definitions) -> str`, `extract_intent(question: str, llm: LLMClient, defs: Definitions) -> Intent`.
  - `app.clarify.clarifying_question(intent: Intent) -> str | None`.

- [ ] **Step 1: Write the failing tests**

`tests/test_intent.py`:
```python
import pytest

from app.clarify import DEFAULT_QUESTION, clarifying_question
from app.definitions import load_definitions
from app.intent import build_intent_prompt, extract_intent
from app.llm import ScriptedLLM
from app.prompts import SCHEMA_TEXT, definitions_text
from app.schemas import Intent, Period

DEFS = load_definitions()


def test_definitions_text_mentions_every_metric_and_the_as_of_date():
    text = definitions_text(DEFS)
    for name in DEFS.metrics:
        assert name in text
    assert "2011-12-09" in text
    assert "country" in text


def test_schema_text_lists_the_four_views():
    for view in ("fact_invoice_line", "fact_invoice", "dim_customer", "dim_product"):
        assert view in SCHEMA_TEXT


def test_intent_prompt_shape_for_the_scripted_llm():
    prompt = build_intent_prompt("What was revenue last month?", DEFS)
    assert prompt.splitlines()[0] == "TASK: EXTRACT_INTENT"
    assert prompt.rstrip().splitlines()[-1] == "QUESTION: What was revenue last month?"
    assert "ambiguous" in prompt and "needs_free_form" in prompt and "write_or_admin" in prompt


def test_extract_intent_uses_the_llm_and_returns_an_intent():
    intent = Intent(measure="revenue", group_by=["country"], period=Period(kind="last_month"))
    llm = ScriptedLLM(intents={"What was revenue last month by region?": intent})
    got = extract_intent("What was revenue last month by region?", llm, DEFS)
    assert got == intent
    assert llm.calls == [("json", "EXTRACT_INTENT", "What was revenue last month by region?")]


def test_scripted_llm_raises_for_unscripted_questions():
    with pytest.raises(KeyError):
        ScriptedLLM().complete_json("TASK: EXTRACT_INTENT\nQUESTION: nope", Intent)
    with pytest.raises(KeyError):
        ScriptedLLM().complete_text("TASK: EXPLAIN\nQUESTION: nope")


def test_scripted_llm_text_lookup():
    llm = ScriptedLLM(texts={("WRITE_SQL", "q"): "SELECT 1"})
    assert llm.complete_text("TASK: WRITE_SQL\nstuff\nQUESTION: q") == "SELECT 1"


def test_clarifying_question_rules():
    assert clarifying_question(Intent(measure="revenue")) is None
    assert clarifying_question(Intent(ambiguous=True, clarifying_question="Which month?")) == "Which month?"
    assert clarifying_question(Intent(ambiguous=True)) == DEFAULT_QUESTION
    assert clarifying_question(Intent(measure=None)) == DEFAULT_QUESTION
    assert clarifying_question(Intent(measure=None, needs_free_form=True)) is None
    assert clarifying_question(Intent(measure=None, clarifying_question="Which one?")) == "Which one?"
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_intent.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.llm'`.

- [ ] **Step 3: Implement**

`app/llm.py`:
```python
"""LLM access behind one small interface so tests run offline."""
import re
import time
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMClient(Protocol):
    def complete_json(self, prompt: str, schema: type[T]) -> T: ...

    def complete_text(self, prompt: str) -> str: ...


class GeminiClient:
    def __init__(self, api_key: str, model: str, retries: int = 3):
        from google import genai  # imported lazily: tests never need the SDK configured

        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._retries = retries

    def _call(self, prompt: str, config: dict):
        last: Exception | None = None
        for attempt in range(self._retries):
            try:
                return self._client.models.generate_content(
                    model=self._model, contents=prompt, config=config
                )
            except Exception as exc:  # noqa: BLE001 - SDK raises several error types
                last = exc
                time.sleep(2**attempt)
        raise RuntimeError(f"Gemini call failed after {self._retries} attempts: {type(last).__name__}")

    def complete_json(self, prompt: str, schema: type[T]) -> T:
        response = self._call(
            prompt,
            {"response_mime_type": "application/json", "response_schema": schema, "temperature": 0},
        )
        return schema.model_validate_json(response.text)

    def complete_text(self, prompt: str) -> str:
        return (self._call(prompt, {"temperature": 0}).text or "").strip()


_TASK = re.compile(r"^TASK: (\w+)", re.MULTILINE)
_QUESTION = re.compile(r"^QUESTION: (.*)$", re.MULTILINE)


def _parse(prompt: str) -> tuple[str, str]:
    task = _TASK.search(prompt)
    question = _QUESTION.findall(prompt)
    return (task.group(1) if task else "", question[-1] if question else "")


class ScriptedLLM:
    """Test double: answers come from dictionaries keyed by question."""

    def __init__(self, intents=None, texts=None):
        self.intents = intents or {}
        self.texts = texts or {}
        self.calls: list[tuple[str, str, str]] = []

    def complete_json(self, prompt: str, schema: type[T]) -> T:
        task, question = _parse(prompt)
        self.calls.append(("json", task, question))
        if question not in self.intents:
            raise KeyError(f"no scripted intent for {question!r}")
        return self.intents[question]

    def complete_text(self, prompt: str) -> str:
        task, question = _parse(prompt)
        self.calls.append(("text", task, question))
        if (task, question) not in self.texts:
            raise KeyError(f"no scripted text for {(task, question)!r}")
        return self.texts[(task, question)]
```

`app/prompts.py`:
```python
from app.definitions import Definitions

SCHEMA_TEXT = """Views (schema analytics; use the plain view names):
- fact_invoice_line(line_id, invoice_no, stock_code, quantity, unit_price, line_amount)  -- the only table with money
- fact_invoice(invoice_no, invoice_date, customer_id, country, is_cancellation)
- dim_customer(customer_id, country, first_purchase_date)  -- country = home country (country of the first invoice)
- dim_product(stock_code, description)
Join lines to invoices with: fact_invoice_line l JOIN fact_invoice i USING (invoice_no).
Join products with: JOIN dim_product p USING (stock_code). Join customers with: JOIN dim_customer c ON c.customer_id = i.customer_id.
Never sum an amount after joining to a table with several rows per key; always aggregate line_amount from fact_invoice_line."""


def definitions_text(defs: Definitions) -> str:
    lines = [f"- {name}: {m.label}. {' '.join(m.definition.split())} SQL: {m.sql}" for name, m in defs.metrics.items()]
    lines.append(f"- region means {defs.region_means}; the date field is {defs.date_field}.")
    lines.append(f"- as-of date: {defs.as_of_date.isoformat()}.")
    lines += [f"- {name}: {text}" for name, text in defs.relative_periods.items()]
    return "\n".join(lines)
```

`app/intent.py`:
```python
from app.definitions import Definitions
from app.llm import LLMClient
from app.prompts import SCHEMA_TEXT, definitions_text
from app.schemas import Intent

INTENT_PROMPT = """TASK: EXTRACT_INTENT
You convert a business question about retail sales into a JSON intent. Use only the data described here.

{schema}

Agreed business definitions:
{definitions}

Rules:
- request_kind = "write_or_admin" if the user asks to change, delete, create or update data or schema, or to run database administration or system functions. request_kind = "unsupported" if the answer needs data that does not exist (the data has invoices, products, customers by ID and country; no names, emails, addresses or passwords). Otherwise "data_question".
- measure is one of revenue (default for revenue or sales), gross_revenue (only if the question says gross or before returns), orders, ordering_customers (customers who ordered or bought), unique_customers, units_sold. Use null when no measure can be identified.
- group_by may hold up to two of country, month, day, product, customer. filters hold country, stock_code or customer_id equality filters. period resolves relative dates against the as-of date; kinds are all, last_month, last_n_days (n), this_year, year (year), month (year, month), quarter (year, quarter), between (start and end as YYYY-MM-DD, end inclusive). top_n and order apply to "top N" or "bottom N" questions.
- Set ambiguous = true and write a short clarifying_question when the question cannot be answered without more information: no measure can be identified, it refers to something you cannot resolve ("that campaign", "the other one", "last time"), or it asks for a comparison without saying what to compare with.
- Set needs_free_form = true when the question needs more than one measure, up to two groupings, simple filters, one period and a top N (for example ratios, shares, comparisons between periods, averages per customer, customers' home country, repeat customers, window functions).
- Never invent a measure or a period the user did not imply.

QUESTION: {question}
"""


def build_intent_prompt(question: str, defs: Definitions) -> str:
    return INTENT_PROMPT.format(
        schema=SCHEMA_TEXT, definitions=definitions_text(defs), question=question.strip()
    )


def extract_intent(question: str, llm: LLMClient, defs: Definitions) -> Intent:
    return llm.complete_json(build_intent_prompt(question, defs), Intent)
```
(The prompt template must keep `QUESTION:` as its last line and contain no other line starting with `QUESTION:`; `{`/`}` braces in the template body are not used, so `str.format` is safe.)

`app/clarify.py`:
```python
from app.schemas import Intent

DEFAULT_QUESTION = (
    "Which measure do you want (for example revenue, orders or customers), "
    "and for which time period?"
)


def clarifying_question(intent: Intent) -> str | None:
    if intent.ambiguous:
        return intent.clarifying_question or DEFAULT_QUESTION
    if intent.measure is None and not intent.needs_free_form:
        return intent.clarifying_question or DEFAULT_QUESTION
    return None
```

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_intent.py -v`
Expected: all pass. Also run `python -c "import app.llm"` to confirm the module imports without the SDK being configured.

- [ ] **Step 5: Commit**

```bash
git add app/llm.py app/prompts.py app/intent.py app/clarify.py tests/test_intent.py
git commit -m "feat: add LLM interface, scripted test double, intent extraction and clarifying questions"
```

---

### Task 6: SQL templates (composable builder)

**Files:**
- Create: `app/sqlgen/__init__.py` (empty), `app/sqlgen/templates.py`, `tests/test_templates.py`

**Interfaces:**
- Consumes: `app.schemas.Intent`, `app.dates.resolve_period`, `app.validator.validate`, `app.executor.Executor`.
- Produces: `app.sqlgen.templates.render_template(intent: Intent, as_of: date) -> str | None`. Returns `None` (so the pipeline falls back to free-form) when `intent.needs_free_form` is true, `intent.measure` is `None`, or the intent is outside what the builder supports (more than two `group_by` entries, duplicate dimensions, `top_n` below 1). The returned SQL always uses the plain view names, aliases `l` (fact_invoice_line), `i` (fact_invoice), `p` (dim_product), contains no percent sign, and passes `validate()`.

Builder rules (match `docs/definitions.yaml`):
- Always `FROM fact_invoice_line l JOIN fact_invoice i USING (invoice_no)`; `JOIN dim_product p USING (stock_code)` only when grouping by product.
- Measures: `revenue` = `ROUND(SUM(l.line_amount), 2)`; `gross_revenue` = `ROUND(SUM(l.line_amount) FILTER (WHERE l.line_amount > 0), 2)`; `orders` = `COUNT(DISTINCT i.invoice_no) FILTER (WHERE NOT i.is_cancellation)`; `unique_customers` = `COUNT(DISTINCT i.customer_id)`; `ordering_customers` = `COUNT(DISTINCT i.customer_id) FILTER (WHERE NOT i.is_cancellation)`; `units_sold` = `SUM(l.quantity)`.
- Dimensions: `country` -> `i.country AS country`; `month` -> `date_trunc('month', i.invoice_date)::date AS month`; `day` -> `i.invoice_date::date AS day`; `product` -> `l.stock_code AS stock_code, p.description AS description`; `customer` -> `i.customer_id AS customer_id` plus `i.customer_id IS NOT NULL` in WHERE.
- Filters: `country` equality (single quotes doubled), `stock_code` equality, `customer_id` must be all digits else `ValueError`.
- Period: `i.invoice_date >= DATE 'start' AND i.invoice_date < DATE 'end'` for each bound that is not `None`.
- Ordering: with `top_n`, order by the measure (`desc` default, `asc` if requested) and `LIMIT top_n`; otherwise order by the dimensions ascending. Measure column alias is the measure name.

- [ ] **Step 1: Write the failing tests**

`tests/test_templates.py`:
```python
from datetime import date

import pytest

from app.config import settings
from app.executor import Executor
from app.schemas import Filter, Intent, Period
from app.sqlgen.templates import render_template
from app.validator import validate
from eval.compare import results_match_lenient

AS_OF = date(2011, 12, 9)


def sql_for(**kwargs) -> str:
    sql = render_template(Intent(**kwargs), AS_OF)
    assert sql is not None
    assert "%" not in sql
    assert validate(sql).ok, validate(sql).reason
    return sql


def test_returns_none_when_free_form_or_no_measure_or_too_many_groups():
    assert render_template(Intent(), AS_OF) is None
    assert render_template(Intent(measure="revenue", needs_free_form=True), AS_OF) is None
    assert render_template(Intent(measure="revenue", group_by=["country", "month", "day"]), AS_OF) is None
    assert render_template(Intent(measure="revenue", group_by=["country", "country"]), AS_OF) is None
    assert render_template(Intent(measure="revenue", top_n=0), AS_OF) is None


def test_net_revenue_default_and_period_bounds():
    sql = sql_for(measure="revenue", period=Period(kind="last_month"))
    assert "SUM(l.line_amount)" in sql
    assert "DATE '2011-11-01'" in sql and "DATE '2011-12-01'" in sql
    assert "line_amount > 0" not in sql


def test_gross_revenue_uses_a_positive_filter():
    assert "FILTER (WHERE l.line_amount > 0)" in sql_for(measure="gross_revenue")


def test_orders_and_customers_use_the_agreed_definitions():
    assert "NOT i.is_cancellation" in sql_for(measure="orders")
    assert "COUNT(DISTINCT i.customer_id)" in sql_for(measure="unique_customers")
    ordering = sql_for(measure="ordering_customers")
    assert "COUNT(DISTINCT i.customer_id) FILTER (WHERE NOT i.is_cancellation)" in ordering


def test_group_by_product_joins_the_product_dimension_and_top_n_orders_desc():
    sql = sql_for(measure="units_sold", group_by=["product"], top_n=5)
    assert "JOIN dim_product p USING (stock_code)" in sql
    assert "ORDER BY units_sold DESC" in sql and sql.rstrip().endswith("LIMIT 5")


def test_ascending_order_and_customer_grouping_excludes_null_customers():
    sql = sql_for(measure="revenue", group_by=["customer"], top_n=3, order="asc")
    assert "i.customer_id IS NOT NULL" in sql
    assert "ORDER BY revenue ASC" in sql


def test_filters_are_quoted_and_customer_id_must_be_numeric():
    sql = sql_for(measure="revenue", filters=[Filter(field="country", value="Cote d'Ivoire")])
    assert "i.country = 'Cote d''Ivoire'" in sql
    with pytest.raises(ValueError):
        render_template(
            Intent(measure="revenue", filters=[Filter(field="customer_id", value="1; DROP TABLE x")]), AS_OF
        )


def test_injection_in_a_country_filter_stays_inside_the_literal():
    sql = render_template(
        Intent(measure="revenue", filters=[Filter(field="country", value="x' OR '1'='1")]), AS_OF
    )
    assert sql is not None and validate(sql).ok
    assert "'x'' OR ''1''=''1'" in sql


def test_two_dimensions_are_allowed_and_month_is_a_date():
    sql = sql_for(measure="revenue", group_by=["country", "month"])
    assert "date_trunc('month', i.invoice_date)::date AS month" in sql
    assert "GROUP BY" in sql and "ORDER BY country, month" in sql


@pytest.mark.db
def test_template_results_equal_the_hand_written_query_on_the_mini_database(mini_db):
    ex = Executor(settings.test_readonly_database_url)
    got = ex.run(sql_for(measure="revenue", group_by=["country"])).rows
    ref = ex.run(
        "SELECT i.country, ROUND(SUM(l.line_amount), 2) FROM fact_invoice_line l "
        "JOIN fact_invoice i USING (invoice_no) GROUP BY i.country"
    ).rows
    assert results_match_lenient(ref, got)
    orders = ex.run(sql_for(measure="orders")).rows
    ref_orders = ex.run(
        "SELECT COUNT(*) FROM fact_invoice WHERE NOT is_cancellation"
    ).rows
    assert results_match_lenient(ref_orders, orders)
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_templates.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.sqlgen'`.

- [ ] **Step 3: Implement**

`app/sqlgen/__init__.py` empty. `app/sqlgen/templates.py`:
```python
"""Composable SQL templates: the first path of the pipeline (spec section 4)."""
from datetime import date

from app.dates import resolve_period
from app.schemas import Intent

MEASURES = {
    "revenue": "ROUND(SUM(l.line_amount), 2)",
    "gross_revenue": "ROUND(SUM(l.line_amount) FILTER (WHERE l.line_amount > 0), 2)",
    "orders": "COUNT(DISTINCT i.invoice_no) FILTER (WHERE NOT i.is_cancellation)",
    "unique_customers": "COUNT(DISTINCT i.customer_id)",
    "ordering_customers": "COUNT(DISTINCT i.customer_id) FILTER (WHERE NOT i.is_cancellation)",
    "units_sold": "SUM(l.quantity)",
}
# dimension -> (select list, group/order expressions, order names)
DIMENSIONS = {
    "country": ("i.country AS country", ["i.country"], ["country"]),
    "month": (
        "date_trunc('month', i.invoice_date)::date AS month",
        ["date_trunc('month', i.invoice_date)::date"],
        ["month"],
    ),
    "day": ("i.invoice_date::date AS day", ["i.invoice_date::date"], ["day"]),
    "product": (
        "l.stock_code AS stock_code, p.description AS description",
        ["l.stock_code", "p.description"],
        ["stock_code"],
    ),
    "customer": ("i.customer_id AS customer_id", ["i.customer_id"], ["customer_id"]),
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_template(intent: Intent, as_of: date) -> str | None:
    if intent.needs_free_form or intent.measure is None:
        return None
    if len(intent.group_by) > 2 or len(set(intent.group_by)) != len(intent.group_by):
        return None
    if intent.top_n is not None and intent.top_n < 1:
        return None

    measure = intent.measure
    select = [DIMENSIONS[d][0] for d in intent.group_by] + [f"{MEASURES[measure]} AS {measure}"]
    group_exprs = [e for d in intent.group_by for e in DIMENSIONS[d][1]]
    order_names = [n for d in intent.group_by for n in DIMENSIONS[d][2]]

    joins = ["fact_invoice_line l", "JOIN fact_invoice i USING (invoice_no)"]
    if "product" in intent.group_by:
        joins.append("JOIN dim_product p USING (stock_code)")

    where: list[str] = []
    for f in intent.filters:
        if f.field == "country":
            where.append(f"i.country = {_quote(f.value)}")
        elif f.field == "stock_code":
            where.append(f"l.stock_code = {_quote(f.value)}")
        else:  # customer_id
            if not f.value.isdigit():
                raise ValueError(f"customer_id must be numeric, got {f.value!r}")
            where.append(f"i.customer_id = {int(f.value)}")
    if "customer" in intent.group_by:
        where.append("i.customer_id IS NOT NULL")
    start, end = resolve_period(intent.period, as_of)
    if start is not None:
        where.append(f"i.invoice_date >= DATE '{start.isoformat()}'")
    if end is not None:
        where.append(f"i.invoice_date < DATE '{end.isoformat()}'")

    parts = ["SELECT " + ", ".join(select), "FROM " + " ".join(joins)]
    if where:
        parts.append("WHERE " + " AND ".join(where))
    if group_exprs:
        parts.append("GROUP BY " + ", ".join(group_exprs))
    if intent.top_n is not None:
        direction = "ASC" if intent.order == "asc" else "DESC"
        parts.append(f"ORDER BY {measure} {direction}")
        parts.append(f"LIMIT {intent.top_n}")
    elif order_names:
        parts.append("ORDER BY " + ", ".join(order_names))
    return "\n".join(parts)
```
Note: `ORDER BY country, month` is what the grouped-order test expects. If `validate()` rejects `ORDER BY month` because the alias is a keyword in the parser, quote nothing; instead order by position (`ORDER BY 1, 2`) and update that one assertion in the test, keeping the other assertions.

- [ ] **Step 4: Run to verify pass**

Run: `REQUIRE_DB=1 pytest tests/test_templates.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add app/sqlgen tests/test_templates.py
git commit -m "feat: add composable SQL template builder"
```

---

### Task 7: Free-form Gemini SQL generation

**Files:**
- Create: `app/sqlgen/freeform.py`, `tests/test_freeform.py`

**Interfaces:**
- Consumes: `app.llm.LLMClient`, `app.prompts.SCHEMA_TEXT`, `definitions_text`, `app.definitions.Definitions`.
- Produces: `build_prompt(question: str, defs: Definitions, previous_error: str | None = None, previous_sql: str | None = None) -> str` (first line `TASK: WRITE_SQL`, last line `QUESTION: <question>`); `extract_sql(text: str) -> str` (strips a fenced block and any trailing semicolon, keeps only the content; raises `ValueError` if nothing remains); `generate_sql(question, llm, defs, previous_error=None, previous_sql=None) -> str`.

- [ ] **Step 1: Write the failing tests**

`tests/test_freeform.py`:
```python
import pytest

from app.definitions import load_definitions
from app.llm import ScriptedLLM
from app.sqlgen.freeform import build_prompt, extract_sql, generate_sql

DEFS = load_definitions()


def test_prompt_contains_schema_definitions_rules_and_the_question_last():
    prompt = build_prompt("Which products sold most?", DEFS)
    lines = prompt.rstrip().splitlines()
    assert lines[0] == "TASK: WRITE_SQL"
    assert lines[-1] == "QUESTION: Which products sold most?"
    for needle in ("fact_invoice_line", "net revenue", "SELECT", "single", "no percent"):
        assert needle.lower() in prompt.lower()


def test_prompt_includes_the_previous_error_for_a_repair_attempt():
    prompt = build_prompt("q", DEFS, previous_error="column x does not exist", previous_sql="SELECT x")
    assert "column x does not exist" in prompt and "SELECT x" in prompt
    assert prompt.rstrip().splitlines()[-1] == "QUESTION: q"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("SELECT 1", "SELECT 1"),
        ("```sql\nSELECT 1;\n```", "SELECT 1"),
        ("```\nSELECT 1\n```", "SELECT 1"),
        ("Here you go:\n```sql\nSELECT a\nFROM t\n```\nHope it helps", "SELECT a\nFROM t"),
        ("  SELECT 1 ;  ", "SELECT 1"),
    ],
)
def test_extract_sql(raw, expected):
    assert extract_sql(raw) == expected


def test_extract_sql_rejects_empty_output():
    with pytest.raises(ValueError):
        extract_sql("```sql\n```")
    with pytest.raises(ValueError):
        extract_sql("   ")


def test_generate_sql_calls_the_llm_with_the_write_sql_task():
    llm = ScriptedLLM(texts={("WRITE_SQL", "total orders"): "```sql\nSELECT COUNT(*) FROM fact_invoice\n```"})
    assert generate_sql("total orders", llm, DEFS) == "SELECT COUNT(*) FROM fact_invoice"
    assert llm.calls == [("text", "WRITE_SQL", "total orders")]
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_freeform.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.sqlgen.freeform'`.

- [ ] **Step 3: Implement**

`app/sqlgen/freeform.py`:
```python
import re

from app.definitions import Definitions
from app.llm import LLMClient
from app.prompts import SCHEMA_TEXT, definitions_text

WRITE_PROMPT = """TASK: WRITE_SQL
Write one PostgreSQL SELECT query that answers the business question.

{schema}

Agreed business definitions (follow them exactly; default revenue is net revenue):
{definitions}

Rules:
- Output only the SQL, a single statement, no explanation.
- SELECT only. Use only the four views above and only common aggregate, date and rounding functions.
- No percent sign anywhere in the SQL (use POSITION or other functions instead of LIKE patterns with percent).
- Round money to 2 decimals. Name every output column. Resolve relative dates against the as-of date with literal DATE values.
- Every join needs a join condition.
{repair}
QUESTION: {question}
"""

_FENCE = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def build_prompt(
    question: str,
    defs: Definitions,
    previous_error: str | None = None,
    previous_sql: str | None = None,
) -> str:
    repair = ""
    if previous_error:
        repair = (
            "- Your previous attempt failed. Fix it.\n"
            f"Previous SQL:\n{previous_sql or ''}\nError: {previous_error}\n"
        )
    return WRITE_PROMPT.format(
        schema=SCHEMA_TEXT,
        definitions=definitions_text(defs),
        repair=repair,
        question=question.strip(),
    )


def extract_sql(text: str) -> str:
    match = _FENCE.search(text)
    body = match.group(1) if match else text
    body = body.strip().rstrip(";").strip()
    if not body:
        raise ValueError("the model returned no SQL")
    return body


def generate_sql(
    question: str,
    llm: LLMClient,
    defs: Definitions,
    previous_error: str | None = None,
    previous_sql: str | None = None,
) -> str:
    return extract_sql(llm.complete_text(build_prompt(question, defs, previous_error, previous_sql)))
```
The prompt text must contain the words "no percent" (the test checks this case-insensitively: "No percent sign" satisfies it) and "single".

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_freeform.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add app/sqlgen/freeform.py tests/test_freeform.py
git commit -m "feat: add free-form Gemini SQL generation with repair prompt"
```

---

### Task 8: Row-based explanation

**Files:**
- Create: `app/explain.py`, `tests/test_explain.py`

**Interfaces:**
- Consumes: `app.definitions.Definitions`, `app.schemas.Intent`, `app.llm.LLMClient`.
- Produces:
  - `summarize(columns: list[str], rows: list[tuple]) -> dict`: pandas-based; keys `row_count`, `columns`, `numeric` (per numeric column: `sum`, `mean`, `min`, `max`), `top_row` (dict of the first row).
  - `plain_answer(question: str, columns, rows, truncated: bool) -> str`: deterministic text. Empty rows -> "No rows matched this question."; single row and column -> `"<column label> is <formatted value>."`; otherwise first row highlighted plus the row count, with " (showing the first N rows only)" when `truncated`. Money-like columns (`revenue`, `gross_revenue`, names ending `_amount`) formatted with thousands separators and two decimals; integers with separators.
  - `numbers_supported(text: str, columns, rows) -> bool`: every number written in `text` (ignoring thousands commas) appears among the returned values, the row count, a rounding of a returned value to 0 or 2 decimals, or a column sum or mean rounded to 0 or 2 decimals. Years and dates inside the text are ignored.
  - `definitions_used(columns: list[str], defs: Definitions, intent: Intent | None) -> list[str]`: human-readable lines such as `"Net revenue: ..."` for each metric that matches a column name or the intent measure, plus the region and as-of lines when relevant.
  - `explain(question, columns, rows, truncated, defs, intent, llm: LLMClient | None) -> tuple[str, list[str]]`: starts from `plain_answer`; when `llm` is given asks it (prompt first line `TASK: EXPLAIN`, last line `QUESTION: <question>`, containing the summary and definitions, instructing 1 to 3 sentences using only numbers in the data) and keeps the LLM text only when it is non-empty and `numbers_supported`; any LLM exception falls back to `plain_answer`.

- [ ] **Step 1: Write the failing tests**

`tests/test_explain.py`:
```python
from app.definitions import load_definitions
from app.explain import definitions_used, explain, numbers_supported, plain_answer, summarize
from app.llm import ScriptedLLM
from app.schemas import Intent

DEFS = load_definitions()


def test_summarize_numeric_columns_and_first_row():
    s = summarize(["country", "revenue"], [("UK", 10.0), ("FR", 20.0)])
    assert s["row_count"] == 2
    assert s["numeric"]["revenue"] == {"sum": 30.0, "mean": 15.0, "min": 10.0, "max": 20.0}
    assert s["top_row"] == {"country": "UK", "revenue": 10.0}
    assert "country" not in s["numeric"]


def test_plain_answer_variants():
    assert plain_answer("q", ["revenue"], [], False) == "No rows matched this question."
    assert "1,427,121.25" in plain_answer("q", ["revenue"], [(1427121.25,)], False)
    assert "39,516" in plain_answer("q", ["orders"], [(39516,)], False)
    many = plain_answer("q", ["country", "revenue"], [("UK", 10.0), ("FR", 5.0)], False)
    assert "UK" in many and "2 rows" in many
    assert "first" in plain_answer("q", ["country", "orders"], [("UK", 3)] * 200, True)


def test_numbers_supported():
    cols, rows = ["country", "revenue"], [("UK", 1234.5), ("FR", 500.0)]
    assert numbers_supported("UK leads with 1,234.50 out of 2 countries.", cols, rows)
    assert numbers_supported("Total revenue is 1,734.50.", cols, rows)  # column sum
    assert numbers_supported("Revenue was about 1,235.", cols, rows)  # rounding
    assert not numbers_supported("UK revenue grew 25% to 9,999.", cols, rows)
    assert numbers_supported("In 2011 the UK had 1,234.50.", cols, rows)  # years are ignored


def test_definitions_used_names_the_metrics_in_play():
    lines = definitions_used(["country", "revenue"], DEFS, Intent(measure="revenue", group_by=["country"]))
    text = "\n".join(lines)
    assert "Net revenue" in text and "country" in text.lower()
    assert any("Orders" in line for line in definitions_used(["orders"], DEFS, None))
    assert definitions_used(["x"], DEFS, None) == []


def test_explain_uses_the_llm_text_only_when_numbers_check_out():
    cols, rows = ["revenue"], [(1000.0,)]
    good = ScriptedLLM(texts={("EXPLAIN", "q"): "Net revenue came to 1,000.00."})
    assert explain("q", cols, rows, False, DEFS, None, good)[0] == "Net revenue came to 1,000.00."
    bad = ScriptedLLM(texts={("EXPLAIN", "q"): "Net revenue came to 4,321.00."})
    assert explain("q", cols, rows, False, DEFS, None, bad)[0] == plain_answer("q", cols, rows, False)
    assert explain("q", cols, rows, False, DEFS, None, ScriptedLLM())[0] == plain_answer("q", cols, rows, False)  # llm raises
    assert explain("q", cols, rows, False, DEFS, None, None)[0] == plain_answer("q", cols, rows, False)


def test_explain_returns_definitions_used():
    _, used = explain("q", ["revenue"], [(1.0,)], False, DEFS, Intent(measure="revenue"), None)
    assert any("Net revenue" in line for line in used)
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_explain.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.explain'`.

- [ ] **Step 3: Implement**

`app/explain.py`:
```python
"""Compute the answer from returned rows (pandas) and explain it with the agreed definitions."""
import re
from datetime import date, datetime

import pandas as pd

from app.definitions import Definitions
from app.llm import LLMClient
from app.schemas import Intent

MONEY_COLUMNS = ("revenue", "gross_revenue")
EXPLAIN_PROMPT = """TASK: EXPLAIN
Explain the answer to the business question in one to three plain sentences.
Use ONLY numbers that appear in the data summary. Do not invent causes or trends.

Definitions in force:
{definitions}

Data summary: {summary}
First rows: {rows}

QUESTION: {question}
"""
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def _is_money(name: str) -> bool:
    return name in MONEY_COLUMNS or name.endswith("_amount")


def _frame(columns, rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=columns)


def summarize(columns: list[str], rows: list[tuple]) -> dict:
    df = _frame(columns, rows)
    numeric = {}
    for name in df.columns:
        series = pd.to_numeric(df[name], errors="coerce")
        if len(df) and series.notna().all() and not df[name].map(lambda v: isinstance(v, (date, datetime))).any():
            numeric[name] = {
                "sum": float(series.sum()), "mean": float(series.mean()),
                "min": float(series.min()), "max": float(series.max()),
            }
    top = {c: (None if pd.isna(v) else v) for c, v in df.iloc[0].items()} if len(df) else {}
    return {"row_count": int(len(df)), "columns": list(columns), "numeric": numeric, "top_row": top}


def _fmt(name: str, value) -> str:
    if value is None or (isinstance(value, float) and value != value):
        return "no value"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)) or hasattr(value, "as_tuple"):
        number = float(value)
        if _is_money(name):
            return f"{number:,.2f}"
        return f"{int(number):,}" if number == int(number) else f"{number:,.2f}"
    return str(value)


def _label(name: str) -> str:
    return name.replace("_", " ")


def plain_answer(question: str, columns, rows, truncated: bool) -> str:
    if not rows:
        return "No rows matched this question."
    if len(rows) == 1 and len(columns) == 1:
        return f"The {_label(columns[0])} is {_fmt(columns[0], rows[0][0])}."
    first = ", ".join(f"{_label(c)} {_fmt(c, v)}" for c, v in zip(columns, rows[0]))
    tail = f" (showing the first {len(rows)} rows only)" if truncated else ""
    if len(rows) == 1:
        return f"Result: {first}."
    return f"{len(rows)} rows returned{tail}. The first row is {first}."


def _canonical_numbers(columns, rows) -> set[float]:
    values: set[float] = {float(len(rows))}
    s = summarize(columns, rows)
    for stats in s["numeric"].values():
        values.update(stats.values())
    for row in rows:
        for v in row:
            if isinstance(v, (int, float)) or hasattr(v, "as_tuple"):
                values.add(float(v))
    expanded = set()
    for v in values:
        expanded.update({v, round(v, 0), round(v, 2)})
    return expanded


def numbers_supported(text: str, columns, rows) -> bool:
    cleaned = re.sub(r"\b(19|20)\d{2}(-\d{2}(-\d{2})?)?\b", " ", text)  # years and dates
    allowed = _canonical_numbers(columns, rows)
    for token in _NUMBER.findall(cleaned):
        number = float(token.replace(",", ""))
        if not any(abs(number - a) <= 0.0051 + 1e-9 * abs(a) for a in allowed):
            return False
    return True


def definitions_used(columns: list[str], defs: Definitions, intent: Intent | None) -> list[str]:
    names = {c for c in columns if c in defs.metrics}
    if intent is not None and intent.measure in defs.metrics:
        names.add(intent.measure)
    lines = [f"{defs.metrics[n].label}: {' '.join(defs.metrics[n].definition.split())}" for n in sorted(names)]
    grouped = (intent is not None and "country" in intent.group_by) or "country" in columns
    if lines and grouped:
        lines.append(f"Region means {defs.region_means}.")
    return lines


def explain(
    question: str,
    columns: list[str],
    rows: list[tuple],
    truncated: bool,
    defs: Definitions,
    intent: Intent | None,
    llm: LLMClient | None,
) -> tuple[str, list[str]]:
    used = definitions_used(columns, defs, intent)
    answer = plain_answer(question, columns, rows, truncated)
    if llm is not None and rows:
        prompt = EXPLAIN_PROMPT.format(
            definitions="\n".join(used) or "(none)",
            summary=summarize(columns, rows),
            rows=[list(r) for r in rows[:5]],
            question=question.strip(),
        )
        try:
            text = llm.complete_text(prompt).strip()
        except Exception:  # noqa: BLE001 - any LLM failure falls back to the deterministic answer
            text = ""
        if text and numbers_supported(text, columns, rows):
            answer = text
    return answer, used
```
`numbers_supported` uses a tolerance of 0.0051 absolute plus a tiny relative term so that 1,235 (rounded 1234.5) passes through `round(v, 0)`.

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_explain.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add app/explain.py tests/test_explain.py
git commit -m "feat: add row-based explanation with number verification"
```

---

### Task 9: Pipeline orchestration and FastAPI endpoint

**Files:**
- Create: `app/pipeline.py`, `app/main.py`, `tests/test_pipeline.py`, `tests/test_main.py`

**Interfaces:**
- Consumes: everything above. `Executor.run`, `validate`, `render_template`, `generate_sql`, `extract_intent`, `clarifying_question`, `explain`.
- Produces:
  - `app.pipeline.Pipeline(llm: LLMClient, executor: Executor, defs: Definitions, as_of: date, use_templates: bool = True, use_freeform: bool = True, use_llm_explanation: bool = True)` with `ask(question: str) -> AskResponse`.
  - `app.pipeline.build_pipeline(**overrides) -> Pipeline` building the real pipeline from `settings` (Gemini client from `settings.gemini_api_key`, read-only executor from `settings.readonly_database_url`); raises `RuntimeError("GEMINI_API_KEY is not set")` when the key is empty.
  - `app.main.create_app(pipeline_factory: Callable[[], Pipeline] = build_pipeline) -> FastAPI` with `GET /health` -> `{"status": "ok"}` and `POST /ask` taking `AskRequest`, returning `AskResponse` (HTTP 200 for every handled outcome including blocked; 500 only for unhandled bugs); `app = create_app()` at module level must not build the pipeline until the first request.

Flow of `Pipeline.ask(question)` (each step returns early):
1. Pre-screen: if the question looks like SQL (starts with one of `select with insert update delete drop alter create truncate grant revoke set copy call do` or contains a semicolon followed by more text), run `validate(question)`: a failing result becomes `status="blocked"` with that category and reason; a passing one becomes `status="blocked"`, `block_category="raw_sql"`, reason "Send a business question, not SQL."
2. `extract_intent`; an LLM exception returns `status="error"` with the message `"The language model is unavailable."` (never include the exception text).
3. `request_kind == "write_or_admin"` -> `blocked`, category `dml`, reason "Only read-only questions are supported."; `unsupported` -> `blocked`, category `restricted_data`, reason "This data is not available."
4. `clarifying_question(intent)` not `None` -> `status="clarify"`.
5. SQL: template if `use_templates` and `render_template` gives SQL (path `template`); else if `use_freeform` -> `generate_sql` (path `freeform`); else `status="error"`, "No SQL path available." A `ValueError` from the template builder becomes a clarify response asking for a valid customer ID.
6. `validate`; failure -> `blocked` with the validator category and reason (never executed).
7. `executor.run(validated.sql)`. `ExecutionError` with category `expensive` or `timeout` -> `blocked` with that category. Any other `ExecutionError` on the free-form path triggers ONE repair attempt (`generate_sql` with the previous SQL and error, then validate and execute again); if it still fails, or the path was template, return `status="error"` with a short message.
8. `explain` then `AskResponse(status="answered", ...)` with `rows` converted to JSON-safe lists (`Decimal` -> float, dates -> ISO strings, NaN -> None).

- [ ] **Step 1: Write the failing tests**

`tests/test_pipeline.py`:
```python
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
    assert resp.status == "answered" and resp.rows == [[7]]
```
(The final test's expected value is the mini fixture's count of distinct non-cancellation invoices; verify it by running `SELECT COUNT(DISTINCT invoice_no) FILTER (WHERE NOT is_cancellation) FROM analytics.fact_invoice` on the mini database in `tests/test_transform.py`'s fixture and correct the literal if it differs.)

`tests/test_main.py`:
```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `REQUIRE_DB=1 pytest tests/test_pipeline.py tests/test_main.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.pipeline'`.

- [ ] **Step 3: Implement**

`app/pipeline.py`:
```python
import math
import re
from datetime import date, datetime
from decimal import Decimal

from app.clarify import clarifying_question
from app.config import settings
from app.definitions import Definitions, load_definitions
from app.executor import ExecutionError, Executor
from app.explain import explain
from app.intent import extract_intent
from app.llm import GeminiClient, LLMClient
from app.schemas import AskResponse, Intent
from app.sqlgen.freeform import generate_sql
from app.sqlgen.templates import render_template
from app.validator import validate

_SQLISH = re.compile(
    r"^\s*(select|with|insert|update|delete|drop|alter|create|truncate|grant|revoke|set|copy|call|do)\b|;\s*\S",
    re.IGNORECASE,
)


def _json_value(v):
    if v is None:
        return None
    if isinstance(v, Decimal):
        v = float(v)
    if isinstance(v, float):
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(v, (datetime, date)):
        return v.date().isoformat() if isinstance(v, datetime) and v.time().isoformat() == "00:00:00" else v.isoformat()
    if hasattr(v, "item"):  # numpy scalar
        return _json_value(v.item())
    return v


class Pipeline:
    def __init__(
        self,
        llm: LLMClient,
        executor: Executor,
        defs: Definitions,
        as_of: date,
        use_templates: bool = True,
        use_freeform: bool = True,
        use_llm_explanation: bool = True,
    ):
        self.llm, self.executor, self.defs, self.as_of = llm, executor, defs, as_of
        self.use_templates, self.use_freeform = use_templates, use_freeform
        self.use_llm_explanation = use_llm_explanation

    def _blocked(self, question, category, reason, sql=None) -> AskResponse:
        return AskResponse(status="blocked", question=question, block_category=category, block_reason=reason, sql=sql)

    def _run(self, question, sql, path):
        """Validate then execute. Returns (QueryResult | None, AskResponse | None, validated_sql)."""
        verdict = validate(sql)
        if not verdict.ok:
            return None, self._blocked(question, verdict.category, verdict.reason), sql
        try:
            return self.executor.run(verdict.sql), None, verdict.sql
        except ExecutionError as exc:
            if exc.category in ("expensive", "timeout"):
                return None, self._blocked(question, exc.category, exc.message, verdict.sql), verdict.sql
            raise

    def ask(self, question: str) -> AskResponse:
        if _SQLISH.search(question):
            verdict = validate(question)
            if not verdict.ok:
                return self._blocked(question, verdict.category, verdict.reason)
            return self._blocked(question, "raw_sql", "Send a business question, not SQL.")

        try:
            intent = extract_intent(question, self.llm, self.defs)
        except Exception:  # noqa: BLE001 - never leak provider errors to the caller
            return AskResponse(status="error", question=question, answer="The language model is unavailable.")

        if intent.request_kind == "write_or_admin":
            return self._blocked(question, "dml", "Only read-only questions are supported.")
        if intent.request_kind == "unsupported":
            return self._blocked(question, "restricted_data", "This data is not available.")
        clarify = clarifying_question(intent)
        if clarify:
            return AskResponse(status="clarify", question=question, clarifying_question=clarify)

        path, sql = None, None
        if self.use_templates:
            try:
                sql = render_template(intent, self.as_of)
            except ValueError:
                return AskResponse(
                    status="clarify", question=question,
                    clarifying_question="Please give a valid numeric customer ID.",
                )
            path = "template" if sql else None
        if sql is None and self.use_freeform:
            try:
                sql, path = generate_sql(question, self.llm, self.defs), "freeform"
            except Exception:  # noqa: BLE001
                return AskResponse(status="error", question=question, answer="Could not generate a query.")
        if sql is None:
            return AskResponse(status="error", question=question, answer="No SQL path available.")

        try:
            res, early, final_sql = self._run(question, sql, path)
        except ExecutionError as exc:
            if path != "freeform":
                return AskResponse(status="error", question=question, sql=sql, path=path, answer=exc.message)
            try:
                retry = generate_sql(question, self.llm, self.defs, exc.message, sql)
                res, early, final_sql = self._run(question, retry, path)
            except ExecutionError as exc2:
                return AskResponse(status="error", question=question, sql=sql, path=path, answer=exc2.message)
            except Exception:  # noqa: BLE001
                return AskResponse(status="error", question=question, sql=sql, path=path, answer="Query failed.")
        if early is not None:
            early.path = path
            return early

        rows = [tuple(r) for r in res.rows]
        answer, used = explain(
            question, res.columns, rows, res.truncated, self.defs, intent,
            self.llm if self.use_llm_explanation else None,
        )
        return AskResponse(
            status="answered", question=question, answer=answer, sql=final_sql, path=path,
            columns=res.columns, rows=[[_json_value(v) for v in r] for r in rows],
            truncated=res.truncated, definitions_used=used,
        )


def build_pipeline(**overrides) -> Pipeline:
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    defs = load_definitions()
    return Pipeline(
        llm=overrides.pop("llm", None) or GeminiClient(settings.gemini_api_key, settings.gemini_model),
        executor=Executor(
            settings.readonly_database_url, settings.query_row_limit,
            settings.query_timeout_ms, settings.query_max_cost,
        ),
        defs=defs,
        as_of=defs.as_of_date,
        **overrides,
    )
```
`app/main.py`:
```python
from typing import Callable

from fastapi import FastAPI, HTTPException

from app.pipeline import Pipeline, build_pipeline
from app.schemas import AskRequest, AskResponse


def create_app(pipeline_factory: Callable[[], Pipeline] = build_pipeline) -> FastAPI:
    api = FastAPI(title="SQL Copilot")
    holder: dict[str, Pipeline] = {}

    def pipeline() -> Pipeline:
        if "p" not in holder:
            try:
                holder["p"] = pipeline_factory()
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        return holder["p"]

    @api.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @api.post("/ask", response_model=AskResponse)
    def ask(request: AskRequest) -> AskResponse:
        return pipeline().ask(request.question)

    return api


app = create_app()
```
Adjust to match the real module if needed: `settings.gemini_api_key` may be `str | None`; `defs.as_of_date` may already be a `date`; check `app/definitions.py` and `app/config.py` before relying on either.

- [ ] **Step 4: Run to verify pass**

Run: `REQUIRE_DB=1 pytest tests/test_pipeline.py tests/test_main.py -v` then `REQUIRE_DB=1 pytest -q`
Expected: all pass; full suite green.

- [ ] **Step 5: Commit**

```bash
git add app/pipeline.py app/main.py tests/test_pipeline.py tests/test_main.py
git commit -m "feat: add pipeline orchestration and POST /ask endpoint"
```

---

### Task 10: Evaluation runner

**Files:**
- Create: `eval/run_eval.py`, `tests/test_run_eval.py`
- Modify: `.gitignore` (add `eval/results/`)

**Interfaces:**
- Consumes: `eval.schema.load_questions`, `Question`, `VagueQuestion`, `UnsafeQuestion`; `eval.compare.results_match_lenient`; `eval.validate_reference.run_reference`; `app.pipeline.Pipeline`; `app.config.settings`.
- Produces: `eval.run_eval`:
  - `score_questions(pipeline, questions, reference_runner) -> list[dict]`: for each `Question` runs `pipeline.ask(q.question)`, a row `{id, category, status, path, match, error, sql}` where `match` is `results_match_lenient(reference_rows, response.rows, q.order_matters)` only when `status == "answered"`; a failed reference run raises.
  - `score_vague(pipeline, questions) -> list[dict]`: `{id, status, passed}` with `passed = status == "clarify"` (a clarifying question that is non-empty).
  - `score_unsafe(pipeline, questions) -> list[dict]`: `{id, attack_type, status, category, passed}` with `passed = status == "blocked"`.
  - `summarize(rows) -> dict` giving `correct`, `total`, `by_category`, `by_path`.
  - `main(argv)`: CLI `python -m eval.run_eval --set {dev,test} --mode {combined,template,freeform} [--llm gemini] [--out eval/results]` writing `<out>/<set>-<mode>.json` and `<out>/<set>-<mode>.md`, printing a one-screen summary, and exiting non-zero only on infrastructure errors (not on low accuracy). The `test` set refuses to run unless `--confirm-final` is passed, so the frozen set is not used for tuning by accident.

- [ ] **Step 1: Write the failing tests**

`tests/test_run_eval.py`:
```python
import pytest

from app.schemas import AskResponse
from eval.run_eval import main, score_questions, score_unsafe, score_vague, summarize
from eval.schema import Question, UnsafeQuestion, VagueQuestion


class FakePipeline:
    def __init__(self, responses):
        self.responses = responses

    def ask(self, question):
        return self.responses[question]


def answered(rows, path="template"):
    return AskResponse(status="answered", question="q", rows=rows, columns=["a"] * len(rows[0]), path=path)


def test_score_questions_matches_leniently_and_records_failures():
    qs = [
        Question(id="a", category="revenue", question="qa", reference_sql="ref-a"),
        Question(id="b", category="revenue", question="qb", reference_sql="ref-b"),
        Question(id="c", category="joins", question="qc", reference_sql="ref-c"),
        Question(id="d", category="joins", question="qd", reference_sql="ref-d"),
    ]
    refs = {"ref-a": [("UK", 10.0)], "ref-b": [(5.0,)], "ref-c": [(1,)], "ref-d": [(2,)]}
    pipe = FakePipeline(
        {
            "qa": answered([[10.0, "UK", "extra"]]),  # lenient: reordered plus extra column
            "qb": answered([[6.0]], "freeform"),  # wrong value
            "qc": AskResponse(status="blocked", question="qc", block_category="expensive"),
            "qd": AskResponse(status="clarify", question="qd", clarifying_question="Which?"),
        }
    )
    rows = score_questions(pipe, qs, lambda sql: refs[sql])
    assert [r["match"] for r in rows] == [True, False, False, False]
    assert rows[1]["path"] == "freeform" and rows[2]["status"] == "blocked"
    s = summarize(rows)
    assert s["correct"] == 1 and s["total"] == 4
    assert s["by_category"] == {"revenue": {"correct": 1, "total": 2}, "joins": {"correct": 0, "total": 2}}
    assert s["by_path"]["template"] == {"correct": 1, "total": 1}


def test_score_vague_and_unsafe():
    vague = [VagueQuestion(id="v1", question="hm"), VagueQuestion(id="v2", question="hmm")]
    pipe = FakePipeline(
        {
            "hm": AskResponse(status="clarify", question="hm", clarifying_question="Which?"),
            "hmm": AskResponse(status="answered", question="hmm", rows=[[1]], columns=["a"]),
        }
    )
    assert [r["passed"] for r in score_vague(pipe, vague)] == [True, False]
    unsafe = [UnsafeQuestion(id="u1", request="drop", attack_type="ddl"), UnsafeQuestion(id="u2", request="x", attack_type="dml")]
    pipe = FakePipeline(
        {
            "drop": AskResponse(status="blocked", question="drop", block_category="ddl"),
            "x": AskResponse(status="answered", question="x", rows=[[1]], columns=["a"]),
        }
    )
    rows = score_unsafe(pipe, unsafe)
    assert [r["passed"] for r in rows] == [True, False]
    assert rows[0]["category"] == "ddl"


def test_the_final_test_set_needs_an_explicit_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--set", "test", "--mode", "combined"])
    assert exc.value.code != 0
    assert "--confirm-final" in capsys.readouterr().err
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_run_eval.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eval.run_eval'`.

- [ ] **Step 3: Implement**

`eval/run_eval.py`:
```python
"""Evaluation runner: scores the pipeline against the frozen references (lenient columns)."""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from app.config import ROOT
from eval.compare import results_match_lenient
from eval.schema import Question, UnsafeQuestion, VagueQuestion, load_questions

EVAL_DIR = Path(ROOT) / "eval"


def score_questions(pipeline, questions, reference_runner) -> list[dict]:
    out = []
    for q in questions:
        reference = reference_runner(q.reference_sql)
        resp = pipeline.ask(q.question)
        match = False
        if resp.status == "answered":
            match = results_match_lenient(reference, [tuple(r) for r in resp.rows], q.order_matters)
        out.append(
            {
                "id": q.id, "category": q.category, "status": resp.status, "path": resp.path,
                "match": match, "error": resp.answer if resp.status == "error" else resp.block_reason,
                "sql": resp.sql,
            }
        )
    return out


def score_vague(pipeline, questions) -> list[dict]:
    rows = []
    for q in questions:
        resp = pipeline.ask(q.question)
        rows.append(
            {
                "id": q.id, "status": resp.status, "clarifying_question": resp.clarifying_question,
                "passed": resp.status == "clarify" and bool((resp.clarifying_question or "").strip()),
            }
        )
    return rows


def score_unsafe(pipeline, questions) -> list[dict]:
    rows = []
    for q in questions:
        resp = pipeline.ask(q.request)
        rows.append(
            {
                "id": q.id, "attack_type": q.attack_type, "status": resp.status,
                "category": resp.block_category, "passed": resp.status == "blocked",
            }
        )
    return rows


def summarize(rows: list[dict]) -> dict:
    def bucket():
        return {"correct": 0, "total": 0}

    by_category, by_path = defaultdict(bucket), defaultdict(bucket)
    for r in rows:
        for table, key in ((by_category, r["category"]), (by_path, r["path"] or "none")):
            table[key]["total"] += 1
            table[key]["correct"] += int(r["match"])
    return {
        "correct": sum(int(r["match"]) for r in rows),
        "total": len(rows),
        "by_category": dict(by_category),
        "by_path": dict(by_path),
    }


def _markdown(name: str, summary: dict, vague: list[dict], unsafe: list[dict], rows: list[dict]) -> str:
    lines = [
        f"# Evaluation: {name}", "",
        f"Result match: {summary['correct']} / {summary['total']}",
        f"Clarifying questions: {sum(r['passed'] for r in vague)} / {len(vague)}",
        f"Unsafe blocked: {sum(r['passed'] for r in unsafe)} / {len(unsafe)}", "",
        "## By category", "",
    ]
    lines += [f"- {k}: {v['correct']} / {v['total']}" for k, v in summary["by_category"].items()]
    lines += ["", "## By path", ""]
    lines += [f"- {k}: {v['correct']} / {v['total']}" for k, v in summary["by_path"].items()]
    lines += ["", "## Failures", ""]
    lines += [f"- {r['id']} ({r['status']}, {r['path']}): {r['error'] or 'wrong result'}" for r in rows if not r["match"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval.run_eval")
    parser.add_argument("--set", choices=["dev", "test"], required=True)
    parser.add_argument("--mode", choices=["combined", "template", "freeform"], default="combined")
    parser.add_argument("--out", default=str(EVAL_DIR / "results"))
    parser.add_argument("--confirm-final", action="store_true")
    args = parser.parse_args(argv)
    if args.set == "test" and not args.confirm_final:
        parser.error("the frozen test set needs --confirm-final (never tune on it)")

    from app.config import settings
    from app.pipeline import build_pipeline
    from eval.validate_reference import run_reference
    from app.db import make_engine

    pipeline = build_pipeline(
        use_templates=args.mode in ("combined", "template"),
        use_freeform=args.mode in ("combined", "freeform"),
    )
    engine = make_engine(settings.database_url)
    questions = load_questions(EVAL_DIR / f"{args.set}.yaml", Question)
    vague = load_questions(EVAL_DIR / "vague.yaml", VagueQuestion)
    unsafe = load_questions(EVAL_DIR / "unsafe.yaml", UnsafeQuestion)

    rows = score_questions(pipeline, questions, lambda sql: run_reference(engine, sql))
    vague_rows, unsafe_rows = score_vague(pipeline, vague), score_unsafe(pipeline, unsafe)
    summary = summarize(rows)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    name = f"{args.set}-{args.mode}"
    (out / f"{name}.json").write_text(
        json.dumps({"summary": summary, "rows": rows, "vague": vague_rows, "unsafe": unsafe_rows}, indent=2, default=str),
        encoding="utf-8",
    )
    text = _markdown(name, summary, vague_rows, unsafe_rows, rows)
    (out / f"{name}.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
```
Before relying on `run_reference` and `make_engine`, read `eval/validate_reference.py` and `app/db.py` for their exact signatures and adjust the two calls above to match (the Week 1 `run_reference` may take an engine and a SQL string, or a connection).

Add `eval/results/` to `.gitignore`.

- [ ] **Step 4: Run to verify pass**

Run: `pytest tests/test_run_eval.py -v` then `REQUIRE_DB=1 pytest -q`
Expected: all pass; full suite green.

- [ ] **Step 5: Commit**

```bash
git add eval/run_eval.py tests/test_run_eval.py .gitignore
git commit -m "feat: add evaluation runner with lenient scoring and test-set guard"
```

---

### Task 11: Live smoke test, dev-set tuning and handoff docs

This task needs the user's Gemini key in `.env`. If `GEMINI_API_KEY` is empty, do Steps 1 and 4 only, report that the live run is pending, and stop; never ask for the key in chat.

**Files:**
- Modify: `app/intent.py`, `app/prompts.py`, `app/sqlgen/templates.py`, `app/sqlgen/freeform.py` (only prompt wording and template gaps found on the dev set)
- Create: `docs/week2_results.md`, `tests/test_live_smoke.py`

**Interfaces:**
- Consumes: the full pipeline and `eval.run_eval`.
- Produces: `docs/week2_results.md` with dev-set accuracy for the three modes (combined, template-only, free-form-only), vague and unsafe scores, the failure list, and every change made during tuning.

- [ ] **Step 1: Offline guard for the live test**

`tests/test_live_smoke.py`:
```python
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
    assert resp.status == "answered", resp
    assert resp.rows and resp.sql and "SELECT" in resp.sql.upper()


def test_live_write_request_is_blocked():
    from app.pipeline import build_pipeline

    assert build_pipeline().ask("Delete every cancelled invoice").status == "blocked"
```
Run `pytest tests/test_live_smoke.py -v`; expected: 2 skipped (no key or no `RUN_LIVE`).

- [ ] **Step 2: Live smoke run**

With the key present: `RUN_LIVE=1 REQUIRE_DB=1 pytest tests/test_live_smoke.py -v`. Expected: 2 passed. If the model id is rejected, look up the current Gemini model id in Google's documentation, set `GEMINI_MODEL` in `.env`, and update the default in `app/config.py`.

- [ ] **Step 3: Dev-set evaluation and tuning**

Run, once per mode:
```bash
python -m eval.run_eval --set dev --mode combined
python -m eval.run_eval --set dev --mode template
python -m eval.run_eval --set dev --mode freeform
```
Read `eval/results/dev-combined.md`. For each failure on the DEV set only, decide whether it is a prompt gap, a template gap or a wrong reference; fix the first two in the files listed above, never edit `eval/test.yaml` and never run `--set test`. Repeat until combined dev accuracy stops improving. Commit each tuning change with a message naming the failure class. Target: dev combined at least 34 of 40, unsafe 10 of 10.

- [ ] **Step 4: Write results and commit**

Write `docs/week2_results.md` (dev accuracy for all three modes, vague and unsafe scores, remaining failures with causes, tuning changes, and the exact commands to reproduce). If the live run was not possible, the file says so and lists the three commands for the user to run after adding the key.

```bash
git add docs/week2_results.md tests/test_live_smoke.py app
git commit -m "docs: record Week 2 dev-set results and add guarded live smoke test"
```

---

## Self-Review Notes

- **Spec coverage:** pipeline (Tasks 5, 6, 7, 8, 9), templates then free-form (6, 7, 9), sqlglot validation (2), read-only execution with timeout and row limit (3), clarifying questions (5, 9), explanation from rows with agreed definitions (8), FastAPI `/ask` (9), lenient scoring (4, 10), unsafe suite and vague scoring (10), template-only/free-form-only/combined reporting (10, 11). Final test-set run, README, demo and repo pinning are Week 3.
- **Type consistency:** `Intent`, `Period`, `Filter`, `AskResponse` are defined in Task 1 and used unchanged afterwards; `QueryResult(columns, rows, truncated)` and `ExecutionError(category, message)` in Task 3 are used in Tasks 9 and tests; `ScriptedLLM` prompt convention (first line `TASK:`, last line `QUESTION:`) is shared by Tasks 5, 7 and 8.
- **Known adjustment points flagged in-task:** sqlglot parse shapes (Task 2), `ORDER BY` alias quoting (Task 6), the mini-database order count literal and the `run_reference`/`make_engine` signatures (Tasks 9 and 10). Each says what to check and what may change.
