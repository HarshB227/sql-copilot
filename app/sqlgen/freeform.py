"""Free-form SQL generation: prompt building, response cleanup, and the LLM call."""
import re

from app.definitions import Definitions
from app.llm import LLMClient
from app.prompts import SCHEMA_TEXT, definitions_text
from app.validator import ALLOWED_FUNCTIONS, MAX_FACT_LINE_REFS, MAX_FACT_LINE_REFS_TOTAL

# Fresh worked examples (question, sql); each is checked against the validator and the real database.
FEWSHOT_EXAMPLES: list[tuple[str, str]] = [
    (
        "Net revenue by country in March 2011",
        "SELECT i.country, ROUND(SUM(l.line_amount), 2) AS net_revenue\n"
        "FROM fact_invoice_line l JOIN fact_invoice i USING (invoice_no)\n"
        "WHERE i.invoice_date >= DATE '2011-03-01' AND i.invoice_date < DATE '2011-04-01'\n"
        "GROUP BY i.country ORDER BY net_revenue DESC",
    ),
    (
        "Share of total net revenue per country",
        "SELECT i.country, ROUND(SUM(l.line_amount), 2) AS net_revenue,\n"
        "ROUND(SUM(l.line_amount) / SUM(SUM(l.line_amount)) OVER (), 4) AS share_of_total\n"
        "FROM fact_invoice_line l JOIN fact_invoice i USING (invoice_no)\n"
        "GROUP BY i.country ORDER BY net_revenue DESC",
    ),
    (
        "How many customers ordered more than once?",
        "SELECT COUNT(*) AS repeat_customers FROM (\n"
        "SELECT customer_id FROM fact_invoice\n"
        "WHERE NOT is_cancellation AND customer_id IS NOT NULL\n"
        "GROUP BY customer_id HAVING COUNT(DISTINCT invoice_no) > 1\n"
        ") r",
    ),
]

_EXAMPLES_TEXT = "\n\n".join(f"Q: {q}\n{sql}" for q, sql in FEWSHOT_EXAMPLES)
_FUNCTIONS_TEXT = ", ".join(sorted(ALLOWED_FUNCTIONS))

WRITE_PROMPT = """TASK: WRITE_SQL
Write one PostgreSQL SELECT query that answers the business question.

{schema}

Agreed business definitions (follow them exactly; default revenue is net revenue):
{definitions}

Rules:
- Output only the SQL, a single statement, no explanation.
- SELECT only. Use only the four views above and only these functions: {functions} (plus window syntax OVER, FILTER and the operators). Any other function is rejected.
- Give every table an alias and qualify columns with it. Join with USING (invoice_no) or an ON that compares columns of both sides. No cross joins, no recursive CTEs, no pg_* names, no information_schema.
- Reference fact_invoice_line at most {max_scope} times per SELECT and {max_total} times in the whole statement.
- For text matching use LIKE or ILIKE (a percent sign in the pattern is fine). No regex operators (~, ~*, SIMILAR TO).
- No TO_CHAR or TO_DATE: use date_trunc, EXTRACT or CAST(... AS date) for dates. Use CASE WHEN ... THEN ... ELSE ... END for conditionals (not IF).
- Sign convention: money and quantities on cancellation invoices are stored as negative numbers. "Value of cancelled/returned invoices or orders" is SUM(line_amount) exactly as stored (negative): do NOT use ABS or negate it. Only when the question asks for units or items "returned" (a count of returned units), report -SUM(quantity) as a positive number.
- dim_customer.country is the customer's home country; use it for where customers are based. fact_invoice.country is where an invoice was shipped/placed.
- Round money to 2 decimals. Name every output column. Resolve relative dates against the as-of date with literal DATE values.

Examples of correct SQL for this schema:
{examples}
{repair}
QUESTION: {question}
"""

_FENCE = re.compile(r"```(?:sql)?[ \t]*\r?\n?(.*?)```", re.DOTALL | re.IGNORECASE)

_OPEN_FENCE = re.compile(r"^```(?:sql)?[ \t]*\r?\n?", re.IGNORECASE)


def build_prompt(
    question: str,
    defs: Definitions,
    previous_error: str | None = None,
    previous_sql: str | None = None,
) -> str:
    repair = ""
    if previous_error:
        # Model output and errors are collapsed to one line so they cannot forge TASK:/QUESTION: lines.
        repair = "\nYour previous attempt failed. Fix it.\n"
        if previous_sql:
            repair += f"Previous SQL: {' '.join(previous_sql.split())}\n"
        repair += f"Error: {' '.join(previous_error.split())}\n"
    # User text goes only on the final QUESTION line, collapsed to one line so it cannot add lines.
    return WRITE_PROMPT.format(
        schema=SCHEMA_TEXT,
        definitions=definitions_text(defs),
        functions=_FUNCTIONS_TEXT,
        max_scope=MAX_FACT_LINE_REFS,
        max_total=MAX_FACT_LINE_REFS_TOTAL,
        examples=_EXAMPLES_TEXT,
        repair=repair,
        question=" ".join(question.split()),
    )


def extract_sql(text: str) -> str:
    match = _FENCE.search(text)
    if match:
        body = match.group(1)
    else:  # opening fence without a closing one
        body = _OPEN_FENCE.sub("", text.strip(), count=1)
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
