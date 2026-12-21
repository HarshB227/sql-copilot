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
