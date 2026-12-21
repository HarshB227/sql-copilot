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
    dev[0] = _q(test[0].id, "revenue")
    assert any("duplicate ids" in p for p in check_counts(dev, test, vague, unsafe))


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


def test_compare_nan_nat_na_equal_none():
    import numpy as np
    import pandas as pd

    assert results_match([(None,)], [(float("nan"),)])
    assert results_match([(None,)], [(np.nan,)])
    assert results_match([(None,)], [(pd.NaT,)])
    assert results_match([(None,)], [(pd.NA,)])
    assert not results_match([(1,)], [(float("nan"),)])


def test_compare_numpy_scalars_match_decimal_and_sort_alike():
    import numpy as np

    a = [(np.int64(5), "x"), (np.float64(2.5), "y"), (np.int64(10), "z")]
    b = [(Decimal("10"), "z"), (Decimal("5"), "x"), (Decimal("2.5"), "y")]
    assert results_match(a, b)
    assert normalize_rows(a) == normalize_rows(b)
    assert normalize_rows([(np.bool_(True),)]) == [(True,)]
    assert isinstance(normalize_rows([(np.bool_(True),)])[0][0], bool)


def test_compare_dates_and_timestamps_canonical():
    import datetime as dt

    import pandas as pd

    assert results_match([(pd.Timestamp("2011-01-01"),)], [(dt.date(2011, 1, 1),)])
    assert results_match([(dt.datetime(2011, 1, 1),)], [(dt.date(2011, 1, 1),)])
    assert not results_match([(pd.Timestamp("2011-01-01 10:30"),)], [(dt.date(2011, 1, 1),)])
    assert normalize_rows([(pd.Timestamp("2011-01-01 10:30"),)]) == [("2011-01-01T10:30:00",)]
    aware = pd.Timestamp("2011-01-01 02:00", tz="Europe/Paris")  # 01:00 UTC
    assert normalize_rows([(aware,)]) == [("2011-01-01T01:00:00",)]
    utc_midnight = pd.Timestamp("2011-01-01", tz="UTC")
    assert normalize_rows([(utc_midnight,)]) == [("2011-01-01",)]


def test_check_crosscheck_coverage_reports_problems():
    from eval.crosscheck import check_crosscheck_coverage

    qs = [_q("a", "revenue"), _q("b", "joins"), _q("c", "dates")]
    reg = {"a": lambda df: [], "stale": lambda df: []}
    problems = check_crosscheck_coverage(qs, reg)
    assert any("fewer than 20" in p for p in problems)
    assert any("b" in p and "joins" in p for p in problems)
    assert any("stale" in p for p in problems)
    # default registry (empty for now) also reports the shortfall
    assert any("fewer than 20" in p for p in check_crosscheck_coverage(qs))

    many = [_q(f"q{i}", "joins" if i % 2 else "revenue") for i in range(20)]
    full = {q.id: (lambda df: []) for q in many}
    assert check_crosscheck_coverage(many, full) == []


@pytest.mark.db
def test_crosscheck_all_agrees_and_disagrees(mini_db, monkeypatch):
    import pandas as pd

    from eval import crosscheck

    ro = make_engine(settings.test_readonly_database_url)
    df = pd.DataFrame({"x": [1, 2, 3]})
    ok = Question(id="ok", category="revenue", question="count",
                  reference_sql="SELECT 3")
    bad = Question(id="bad", category="revenue", question="count2",
                   reference_sql="SELECT 4")
    skipped = Question(id="skip", category="revenue", question="s",
                       reference_sql="SELECT 1")
    monkeypatch.setitem(crosscheck.CROSSCHECKS, "ok", lambda d: [(len(d),)])
    monkeypatch.setitem(crosscheck.CROSSCHECKS, "bad", lambda d: [(len(d),)])
    assert crosscheck.crosscheck_all(ro, df, [ok, skipped]) == []
    problems = crosscheck.crosscheck_all(ro, df, [ok, bad, skipped])
    assert len(problems) == 1 and problems[0].startswith("bad:")


def test_validate_questions_flags_percent_sign():
    class Boom:
        def connect(self):
            raise AssertionError("must not run SQL containing a percent sign")

    q = Question(id="p", category="revenue", question="pct",
                 reference_sql="SELECT 'a' LIKE 'a%'")
    problems = validate_questions(Boom(), [q])
    assert problems == ["p: reference SQL contains a percent sign"]
