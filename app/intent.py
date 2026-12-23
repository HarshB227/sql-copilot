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
- Set needs_free_form = true only when the question needs MORE than one measure, MORE than two groupings, anything beyond simple equality filters (country, stock_code, customer_id), more than one period, or logic such as ratios, shares, comparisons between periods, averages per customer, customers' home country (dim_customer.country), repeat customers or window functions. Questions that fit one measure plus up to two groupings, simple filters, one period and an optional top N use templates (needs_free_form false).
- Customer location: when the question says customers are "based" in a place, asks for a customer's "home country", or says "customers from/in/of <country>" (the customer's location rather than where an invoice was shipped or placed), set needs_free_form = true so the SQL uses dim_customer.country. Plain "revenue/orders/sales in or from <country>" (by invoice country) stays on templates.
- Never invent a measure or a period the user did not imply.

QUESTION: {question}
"""


def build_intent_prompt(question: str, defs: Definitions) -> str:
    # User text goes only on the final QUESTION line, collapsed to one line so it cannot add lines.
    return INTENT_PROMPT.format(
        schema=SCHEMA_TEXT, definitions=definitions_text(defs), question=" ".join(question.split())
    )


def extract_intent(question: str, llm: LLMClient, defs: Definitions) -> Intent:
    return llm.complete_json(build_intent_prompt(question, defs), Intent)
