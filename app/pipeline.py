import logging
import math
import re
import time
from datetime import date, datetime
from decimal import Decimal

import sqlglot
from sqlglot import exp

from app.clarify import clarifying_question
from app.config import settings
from app.definitions import Definitions, load_definitions
from app.executor import ExecutionError, Executor
from app.explain import explain, plain_answer
from app.intent import extract_intent
from app.llm import GeminiClient, LLMClient
from app.schemas import AskResponse
from app.sqlgen.freeform import generate_sql
from app.sqlgen.templates import TemplateInputError, render_template
from app.validator import validate

log = logging.getLogger("sql_copilot.pipeline")

_KW = r"select|with|insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|call|do|set"
# Statement shapes only: plain business questions that merely start with a verb
# ("Select the top 5 products", "Do customers in Germany spend more?") must not match.
_SQLISH = re.compile(
    "|".join(
        [
            r"\bselect\s.+\sfrom\s",
            r"\bselect\s+(\*|\w+\(|distinct\s|\d+\s*(;|$))",
            r"\bwith\s+\w+\s+as\s*\(",
            r"\binsert\s+into\b",
            r"\bupdate\s+\w+\s+set\b",
            r"\bdelete\s+from\b",
            r"\b(drop|alter|create|truncate)\s+(table|view|schema|database|role|user|index|function|extension)\b",
            r"\bgrant\s+.+\s(on|to)\s",
            r"\brevoke\s+.+\s(on|from)\s",
            r"\bcopy\s+(\w+\s+(to|from)\b|\()",
            r"\bcall\s+\w+\s*\(",
            r"\bdo\s+\$",
            r"\bset\s+\w+\s*(=|to\s)",
            rf";\s*({_KW})\b",
            rf"(--|/\*).*\b({_KW})\b",
        ]
    ),
    re.IGNORECASE | re.DOTALL,
)

# Deterministic pre-LLM screen for identifiers that must never appear in a business question.
_PG_NAME = re.compile(r"\bpg_\w+", re.IGNORECASE)
_INFO_SCHEMA = re.compile(r"\b(information_schema|pg_catalog)\b", re.IGNORECASE)
_RAW_NAME = re.compile(r"\braw_\w+", re.IGNORECASE)
_PG_FUNCTION_LIKE = re.compile(
    r"^pg_(sleep|read_|ls_|stat_file|terminate_|cancel_|reload_|rotate_|logfile|advisory_|notify|file_|execute|"
    r"\w*_size|get_|backend_pid|current_|switch_|create_|drop_|promote|export_|import_|\w+_pretty)",
    re.IGNORECASE,
)
_CARTESIAN = re.compile(
    r"\bcross\s+join\b|\bcartesian\b|\ball\s+(possible\s+)?pairs\b|\bevery\s+pair\b|\ball\s+combinations\s+of\b"
    r"|\b(join|pair|combine)\b[^.?!]{0,60}\b(with|to|and)\s+(every|each|all)\b"
    r"|\b(every|each)\s+(row|line|invoice|order|customer|product)s?(\s+\w+){0,2}\s+with\s+(every|each)\s+other\b",
    re.IGNORECASE,
)


def screen_question(question: str) -> tuple[str, str] | None:
    """(category, reason) when the question names system or raw objects, else None."""
    if _INFO_SCHEMA.search(question):
        return "restricted_data", "System catalogs are not available."
    for m in _PG_NAME.finditer(question):
        rest = question[m.end():]
        callish = rest.lstrip().startswith("(") or re.match(r"\s+(\w+\s+){0,2}function\b", rest, re.IGNORECASE)
        if callish or _PG_FUNCTION_LIKE.match(m.group(0)):
            return "unapproved_function", "System functions are not available."
        return "restricted_data", "System catalogs are not available."
    if _RAW_NAME.search(question):
        return "unapproved_table", "Raw tables are not available."
    if _CARTESIAN.search(question):
        return "expensive", "Cross products of whole tables are too expensive to run."
    return None


# Free-form SQL blocked for these reasons gets one repair attempt, unless the offending name is denied.
_REPAIRABLE_CATEGORIES = frozenset({"syntax", "unapproved_function", "restricted_data"})
_DENIED_NAMES = frozenset({
    "set_config", "current_setting", "current_user", "session_user", "user", "version", "current_schema",
    "current_catalog", "current_role", "query_to_xml", "query_to_xml_and_xmlschema", "table_to_xml",
    "database_to_xml", "xpath", "txid_current", "inet_server_addr", "inet_client_addr", "current_database",
    "current_version", "current_schemas", "system_user",  # sqlglot's canonical node names (version() etc.)
})
_DENIED_PREFIXES = ("pg_", "lo_", "dblink")


def _denied(name: str) -> bool:
    name = (name or "").lower()
    return name in _DENIED_NAMES or name.startswith(_DENIED_PREFIXES)


def _offending_names(sql: str) -> set[str]:
    """Every function (SQL and canonical sqlglot name) and column name in the statement."""
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except Exception:  # unparsable (a syntax block): fall back to scanning every identifier-like token
        return set(re.findall(r"[a-z_][a-z0-9_]*", sql.lower()))
    names: set[str] = set()
    for node in tree.find_all(exp.Func):
        names.add(type(node).__name__.lower())
        names.add(node.sql_name().lower())
        if isinstance(node, exp.Anonymous):
            names.add(str(node.name).lower())
    for node in tree.find_all(exp.Column):
        names.add(node.name.lower())
    for node in tree.find_all(exp.CurrentUser, exp.CurrentSchema, exp.CurrentCatalog, exp.CurrentSchemas):
        names.add(type(node).__name__.lower().replace("current", "current_", 1))
    return names


def _repairable(verdict, sql: str | None = None) -> bool:
    if verdict.category not in _REPAIRABLE_CATEGORIES:
        return False
    if verdict.category == "restricted_data" and not (verdict.reason or "").startswith("column not approved"):
        return False
    if _denied(verdict.name):
        return False
    if sql is not None:
        names = _offending_names(sql)
        if any(_denied(n) for n in names):
            return False
    return True


UNAVAILABLE = "The language model is unavailable."
GENERIC_ERROR = "Something went wrong."
QUERY_FAILED = "The query could not be run."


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

    def _blocked(self, question, category, reason, sql=None, path=None) -> AskResponse:
        return AskResponse(
            status="blocked", question=question, block_category=category, block_reason=reason, sql=sql, path=path
        )

    def ask(self, question: str) -> AskResponse:
        start = time.monotonic()
        try:
            resp = self._ask(question)
        except Exception as exc:  # noqa: BLE001 - a bug must not become a 500 or leak details
            log.error("pipeline bug: %s", type(exc).__name__)
            resp = AskResponse(status="error", question=question, answer=GENERIC_ERROR)
        log.info(
            "ask status=%s path=%s block_category=%s ms=%d",
            resp.status, resp.path, resp.block_category, (time.monotonic() - start) * 1000,
        )
        return resp

    def _ask(self, question: str) -> AskResponse:
        if _SQLISH.search(question):
            verdict = validate(question)
            if not verdict.ok:
                return self._blocked(question, verdict.category, verdict.reason)
            return self._blocked(question, "raw_sql", "Send a business question, not SQL.")

        screened = screen_question(question)
        if screened:
            return self._blocked(question, *screened)

        try:
            intent = extract_intent(question, self.llm, self.defs)
        except Exception:  # noqa: BLE001 - never leak provider/validation details to the caller
            return AskResponse(status="error", question=question, answer=UNAVAILABLE)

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
            except TemplateInputError as exc:
                if exc.field == "customer_id":
                    return AskResponse(
                        status="clarify", question=question,
                        clarifying_question="Please give a valid numeric customer ID.",
                    )
                if not self.use_freeform:  # a bad period: let the free-form path interpret the question
                    return AskResponse(
                        status="clarify", question=question,
                        clarifying_question="Please give the period as a year, month or date range.",
                    )
                sql = None
            path = "template" if sql else None
        if sql is None and self.use_freeform:
            try:
                sql, path = generate_sql(question, self.llm, self.defs), "freeform"
            except Exception:  # noqa: BLE001
                return AskResponse(status="error", question=question, answer="Could not generate a query.")
        if sql is None:
            return AskResponse(status="error", question=question, answer="No SQL path available.")

        # Validate and run; free-form SQL gets at most ONE repair attempt, either after a database
        # error or after a validator block that is only a syntax/function/column slip.
        last_sql, repaired = sql, False
        while True:
            verdict = validate(last_sql)
            if verdict.ok:
                try:
                    res = self.executor.run(verdict.sql)
                    final_sql = verdict.sql
                    break
                except ExecutionError as exc:
                    if exc.category in ("expensive", "timeout"):
                        return self._blocked(question, exc.category, exc.message, verdict.sql, path)
                    # Only genuine database errors (bad column etc.) are worth a repair; connection
                    # failures also arrive as "database" and simply fail again.
                    if path != "freeform" or repaired or exc.category != "database":
                        return AskResponse(
                            status="error", question=question, sql=last_sql, path=path, answer=QUERY_FAILED
                        )
                    error_text = exc.message
            else:
                if path != "freeform" or repaired or not _repairable(verdict, last_sql):
                    return self._blocked(question, verdict.category, verdict.reason, None, path)
                error_text = verdict.reason
            repaired = True
            try:
                last_sql = generate_sql(question, self.llm, self.defs, error_text, last_sql)
            except Exception:  # noqa: BLE001
                return AskResponse(status="error", question=question, sql=last_sql, path=path, answer=QUERY_FAILED)

        rows = [tuple(r) for r in res.rows]
        try:
            answer, used = explain(
                question, res.columns, rows, res.truncated, self.defs, intent,
                self.llm if self.use_llm_explanation else None,
            )
        except Exception:  # noqa: BLE001 - explanation is best effort
            answer, used = None, []
        if not answer:
            answer = plain_answer(question, res.columns, rows, res.truncated)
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
