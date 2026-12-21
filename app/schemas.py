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
