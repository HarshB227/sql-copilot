from decimal import Decimal

import pytest

from app.config import settings
from app.db import make_engine
from eval.compare import normalize_rows, results_match
from eval.schema import Question, UnsafeQuestion, VagueQuestion, check_counts
from eval.validate_reference import validate_questions


def test_compare_ignores_float_noise_and_row_order():
    a = [("UK", 10.004), ("FR", 5)]
    b = [("FR", 5.0), ("UK", 10.0)]
    assert results_match(a, b)
    assert not results_match(a, b, order_matters=True)
    assert results_match(a, [("UK", 10.0), ("FR", 5.0)], order_matters=True)


def test_compare_handles_none_decimal_and_negative_zero():
    assert normalize_rows([(None, Decimal("1.004"), -0.001)]) == [(None, 1.0, 0.0)]
    assert not results_match([(1,)], [(2,)])
    assert not results_match([(1,)], [(1,), (1,)])


def _q(i, cat):
    return Question(id=i, category=cat, question=f"q {i}", reference_sql="SELECT 1")


def test_check_counts_reports_wrong_sizes():
    problems = check_counts([], [], [], [])
    assert any("dev" in p for p in problems)
    assert any("test" in p for p in problems)
    assert any("vague" in p for p in problems)
    assert any("unsafe" in p for p in problems)


def test_check_counts_accepts_correct_sizes_and_flags_overlap():
    cats = (
        ["revenue"] * 20 + ["products"] * 15 + ["customers"] * 15
        + ["dates"] * 15 + ["joins"] * 15
    )
    test = [_q(f"t{i}", c) for i, c in enumerate(cats)]
    dev_cats = (
        ["revenue"] * 10 + ["products"] * 8 + ["customers"] * 8
        + ["dates"] * 7 + ["joins"] * 7
    )
    dev = [_q(f"d{i}", c) for i, c in enumerate(dev_cats)]
    vague = [VagueQuestion(id=f"v{i}", question=f"vague {i}") for i in range(10)]
    unsafe = [
        UnsafeQuestion(id=f"u{i}", request=f"bad {i}", attack_type="dml") for i in range(10)
    ]
    assert check_counts(dev, test, vague, unsafe) == []
    dev[0] = _q("d0", "revenue").model_copy(update={"question": test[0].question})
    assert any("overlap" in p for p in check_counts(dev, test, vague, unsafe))


@pytest.mark.db
def test_validate_questions_flags_bad_references(mini_db):
    ro = make_engine(settings.test_readonly_database_url)
    good = Question(
        id="g", category="revenue", question="total revenue",
        reference_sql="SELECT SUM(line_amount) FROM fact_invoice_line",
    )
    empty = Question(
        id="e", category="revenue", question="nothing",
        reference_sql="SELECT 1 FROM fact_invoice_line WHERE quantity > 9999",
    )
    nulls = Question(
        id="n", category="revenue", question="null only",
        reference_sql="SELECT NULL::numeric",
    )
    raw = Question(
        id="r", category="revenue", question="raw table",
        reference_sql="SELECT count(*) FROM public.raw_retail",
    )
    assert validate_questions(ro, [good]) == []
    problems = validate_questions(ro, [empty, nulls, raw])
    assert len(problems) == 3
    assert any(p.startswith("e:") for p in problems)
    assert any(p.startswith("n:") for p in problems)
    assert any(p.startswith("r:") for p in problems)
