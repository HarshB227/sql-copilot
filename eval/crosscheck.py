"""Independent pandas answers for a sample of reference questions.

Each function takes the cleaned DataFrame (data.clean_pandas.clean_frame) and
returns rows in the same column order as the reference SQL. Register one per
question id. Each answer is derived from the question wording and the business
definitions (docs/definitions.yaml), not copied from the SQL.
"""
from collections.abc import Callable

import pandas as pd
from sqlalchemy import Engine

from eval.compare import results_match
from eval.pandas_helpers import (
    first_purchase, home_country, in_range, month_start, product_names, round_half_up, rows,
)
from eval.schema import Question
from eval.validate_reference import run_reference

CROSSCHECKS: dict[str, Callable[[pd.DataFrame], list[tuple]]] = {}


def register(qid: str):
    def deco(fn):
        CROSSCHECKS[qid] = fn
        return fn
    return deco


def _sales(df):
    """Lines on non-cancellation invoices."""
    return df[~df["is_cancellation"]]


def _known(df):
    """Lines that carry a customer id."""
    return df[df["customer_id"].notna()]


def _name(df, stock_code):
    return product_names(df).get(stock_code)


def _named(df, per_product: pd.Series) -> list[tuple]:
    """(stock_code, description, value) rows from a Series indexed by stock code."""
    names = product_names(df)
    return [(k, names.get(k), v) for k, v in per_product.items()]


def _top(per_key: pd.Series, n: int, ascending: bool = False) -> pd.Series:
    """Top n by value, ties broken by key ascending."""
    d = per_key.rename("v").rename_axis("k").reset_index()
    d = d.sort_values(["v", "k"], ascending=[ascending, True])
    return d.head(n).set_index("k")["v"]


# ---------------------------------------------------------------- revenue
@register("rev-001")
def _rev_001(df):
    return [(df.loc[in_range(df, "2011-11-01", "2011-12-01"), "line_amount"].sum(),)]


@register("rev-002")
def _rev_002(df):
    m = in_range(df, "2011-11-01", "2011-12-01")
    return rows(df[m].groupby("country")["line_amount"].sum())


@register("rev-003")
def _rev_003(df):
    m = in_range(df, "2011-01-01", "2012-01-01") & (df["line_amount"] > 0)
    return [(df.loc[m, "line_amount"].sum(),)]


@register("rev-010")
def _rev_010(df):
    y = df[in_range(df, "2011-01-01", "2012-01-01")]
    uk = y.loc[y["country"] == "United Kingdom", "line_amount"].sum()
    return [(round_half_up(uk / y["line_amount"].sum(), 4),)]


@register("rev-011")
def _rev_011(df):
    return [(df.loc[df["is_cancellation"], "line_amount"].sum(),)]


@register("rev-013")
def _rev_013(df):
    y = df[in_range(df, "2011-01-01", "2012-01-01")]
    return [(y.loc[y["country"] != "United Kingdom", "line_amount"].sum(),)]


@register("rev-015")
def _rev_015(df):
    m = in_range(df, "2010-11-01", "2010-12-01") | in_range(df, "2011-11-01", "2011-12-01")
    sub = df[m]
    return rows(sub.groupby(month_start(sub["invoice_date"]))["line_amount"].sum())


@register("rev-016")
def _rev_016(df):
    return [(df.loc[in_range(df, "2011-01-01", "2012-01-01"), "line_amount"].mean(),)]


@register("rev-017")
def _rev_017(df):
    y = df[in_range(df, "2011-01-01", "2012-01-01")]
    returns = y.loc[y["line_amount"] < 0, "line_amount"].sum()
    return [(-returns,)]  # gross minus net equals the size of the negative lines


# --------------------------------------------------------------- products
@register("prod-001")
def _prod_001(df):
    y = df[in_range(df, "2011-01-01", "2012-01-01")]
    return _named(df, _top(y.groupby("stock_code")["line_amount"].sum(), 5))


@register("prod-002")
def _prod_002(df):
    s = _sales(df)
    return [(s.loc[in_range(s, "2011-11-01", "2011-12-01"), "stock_code"].nunique(),)]


@register("prod-003")
def _prod_003(df):
    return _named(df, _top(_sales(df).groupby("stock_code")["quantity"].sum(), 10))


@register("prod-005")
def _prod_005(df):
    s = _sales(df)
    s = s[in_range(s, "2011-03-01", "2011-04-01")]
    return _named(df, _top(s.groupby("stock_code")["quantity"].sum(), 1))


@register("prod-008")
def _prod_008(df):
    return [(df.loc[df["is_cancellation"], "stock_code"].nunique(),)]


@register("prod-009")
def _prod_009(df):
    c = df[df["is_cancellation"]]
    return _named(df, _top(-c.groupby("stock_code")["quantity"].sum(), 1))


@register("prod-012")
def _prod_012(df):
    k = _known(_sales(df))
    return [((k.groupby("stock_code")["customer_id"].nunique() > 50).sum(),)]


@register("prod-013")
def _prod_013(df):
    s = _sales(df)
    return [(s.loc[s["stock_code"] == "85123A", "price"].astype(float).mean(),)]


@register("prod-014")
def _prod_014(df):
    s = _sales(df).assign(price=lambda d: d["price"].astype(float))
    g = s.groupby("stock_code")
    ok = g["quantity"].sum() >= 100
    return _named(df, _top(g["price"].mean()[ok], 1))


# -------------------------------------------------------------- customers
@register("cust-001")
def _cust_001(df):
    s = _known(_sales(df))
    return [(s.loc[in_range(s, "2011-01-01", "2012-01-01"), "customer_id"].nunique(),)]


@register("cust-002")
def _cust_002(df):
    return rows(_top(_known(df).groupby("customer_id")["line_amount"].sum(), 10))


@register("cust-003")
def _cust_003(df):
    ordered = first_purchase(df).dropna().index  # customers with a non-cancellation invoice
    return rows(_top(home_country(df)[ordered].value_counts(), 5).rename("customers"))


@register("cust-006")
def _cust_006(df):
    fp = pd.to_datetime(first_purchase(df)).dropna()
    return rows(fp.groupby(month_start(fp)).size())


@register("cust-007")
def _cust_007(df):
    orders = _known(_sales(df)).groupby("customer_id")["invoice"].nunique()
    return [((orders > 10).sum(),)]


@register("cust-009")
def _cust_009(df):
    return [(_known(df[df["is_cancellation"]])["customer_id"].nunique(),)]


@register("cust-012")
def _cust_012(df):
    s = _known(_sales(df))
    s = s[in_range(s, "2010-01-01", "2012-01-01")]
    years = s.groupby("customer_id")["invoice_date"].apply(lambda x: x.dt.year.nunique())
    return [((years == 2).sum(),)]


@register("cust-013")
def _cust_013(df):
    per_customer = _known(df).groupby("customer_id")["line_amount"].sum()
    top10 = _top(per_customer, 10).sum()
    return [(round_half_up(top10 / df["line_amount"].sum(), 4),)]


@register("cust-014")
def _cust_014(df):
    orders = _known(_sales(df)).groupby("customer_id")["invoice"].nunique()
    return [((orders == 1).sum(),)]


# ------------------------------------------------------------------ dates
@register("date-001")
def _date_001(df):
    y = df[in_range(df, "2011-01-01", "2012-01-01")]
    return rows(y.groupby(month_start(y["invoice_date"]))["line_amount"].sum())


@register("date-002")
def _date_002(df):
    s = _sales(df)
    return [(s.loc[in_range(s, "2011-12-03", "2011-12-10"), "invoice"].nunique(),)]


@register("date-003")
def _date_003(df):
    s = _sales(df)
    s = s[in_range(s, "2011-01-01", "2012-01-01")]
    return rows(s.groupby(month_start(s["invoice_date"]))["invoice"].nunique())


@register("date-004")
def _date_004(df):
    y = df[in_range(df, "2011-01-01", "2012-01-01")]
    sunday_first = (y["invoice_date"].dt.dayofweek + 1) % 7  # Postgres dow: Sunday is 0
    return rows(y.groupby(sunday_first)["line_amount"].sum())


@register("date-005")
def _date_005(df):
    s = _sales(df)
    per_day = s.groupby(s["invoice_date"].dt.date)["invoice"].nunique()
    return rows(_top(per_day, 1))


@register("date-007")
def _date_007(df):
    s = _sales(df)
    return [(s["invoice_date"].min().date(), s["invoice_date"].max().date())]


@register("date-010")
def _date_010(df):
    s = _sales(df)
    s = s[in_range(s, "2011-12-03", "2011-12-10")]
    return rows(s.groupby(s["invoice_date"].dt.date)["invoice"].nunique())


@register("date-011")
def _date_011(df):
    s = _sales(df)
    s = s[in_range(s, "2011-01-01", "2012-01-01")]
    return [(s["invoice_date"].dt.date.nunique(),)]


# ------------------------------------------------------------------ joins
@register("join-001")
def _join_001(df):
    k = _known(df)
    return rows(k.groupby(k["customer_id"].map(home_country(df)))["line_amount"].sum())


@register("join-002")
def _join_002(df):
    g = df[df["country"] == "Germany"]
    return _named(df, _top(g.groupby("stock_code")["line_amount"].sum(), 5))


@register("join-003")
def _join_003(df):
    m = (df["stock_code"] == "85123A") & in_range(df, "2011-01-01", "2012-01-01")
    return rows(df[m].groupby("country")["line_amount"].sum())


@register("join-004")
def _join_004(df):
    k = _known(df).assign(home=lambda d: d["customer_id"].map(home_country(df)))
    k = k[k["country"] != k["home"]]
    return rows(k.groupby("home")["line_amount"].sum())


@register("join-005")
def _join_005(df):
    k = _known(_sales(df))
    return _named(df, _top(k.groupby("stock_code")["customer_id"].nunique(), 10))


@register("join-006")
def _join_006(df):
    per = df.groupby(["country", "stock_code"])["line_amount"].sum().reset_index()
    per = per.sort_values(["country", "line_amount", "stock_code"], ascending=[True, False, True])
    best = per.groupby("country").head(1)
    names = product_names(df)
    return [(r.country, r.stock_code, names.get(r.stock_code), r.line_amount)
            for r in best.itertuples()]


@register("join-007")
def _join_007(df):
    fp = pd.to_datetime(first_purchase(df))
    ids = fp.index[(fp >= "2010-01-01") & (fp < "2010-02-01")]
    return [(df.loc[df["customer_id"].isin(ids), "line_amount"].sum(),)]


@register("join-008")
def _join_008(df):
    de = home_country(df)
    ids = de.index[de == "Germany"]
    s = _sales(df)
    return [(s.loc[s["customer_id"].isin(ids), "stock_code"].nunique(),)]


@register("join-009")
def _join_009(df):
    k = _known(df)
    home = k["customer_id"].map(home_country(df))
    orders = _sales(k).groupby(home)["invoice"].nunique()
    revenue = k.groupby(home)["line_amount"].sum()
    out = pd.concat([orders.rename("orders"), revenue.rename("revenue")], axis=1)
    out["orders"] = out["orders"].fillna(0)
    return rows(out)


@register("join-010")
def _join_010(df):
    k = _known(df)
    returners = set(k.loc[k["is_cancellation"], "customer_id"])
    k = k[k["customer_id"].isin(returners)]
    return rows(k.groupby(k["customer_id"].map(home_country(df)))["line_amount"].sum())


@register("join-011")
def _join_011(df):
    s = _sales(df)
    g = s.groupby("country")
    return rows((g["quantity"].sum() / g["invoice"].nunique()).map(lambda v: round_half_up(v, 2)))


@register("join-012")
def _join_012(df):
    top = _top(df.groupby("stock_code")["line_amount"].sum(), 1).index[0]
    s = _known(_sales(df))
    buyers = set(s.loc[s["stock_code"] == top, "customer_id"])
    return [(df.loc[df["customer_id"].isin(buyers), "line_amount"].sum(),)]


@register("join-013")
def _join_013(df):
    s = _known(_sales(df))
    s = s[s["stock_code"].isin(["85123A", "22423"])]
    both = s.groupby("customer_id")["stock_code"].nunique()
    both = both[both == 2].index
    home = home_country(df)
    return [(c, home[c]) for c in both]


@register("join-014")
def _join_014(df):
    k = _known(df)
    per_customer = k.groupby("customer_id")["line_amount"].sum()
    avg = per_customer.groupby(home_country(df).reindex(per_customer.index)).mean()
    return rows(avg.map(lambda v: round_half_up(v, 2)))


@register("join-015")
def _join_015(df):
    k = _known(df)
    k = k[k["stock_code"] == "85123A"]
    home = k["customer_id"].map(home_country(df))
    revenue = k.groupby(home)["line_amount"].sum()
    buyers = _sales(k).groupby(home)["customer_id"].nunique().reindex(revenue.index, fill_value=0)
    return rows(pd.concat([buyers, revenue], axis=1))


# ------------------------------------------------- dev-set join questions
@register("dev-034")
def _dev_034(df):
    k = _known(_sales(df))
    k = k[in_range(k, "2011-01-01", "2012-01-01")]
    per_country = k.groupby(k["customer_id"].map(home_country(df)))["customer_id"].nunique()
    return rows(_top(per_country, 1))


@register("dev-035")
def _dev_035(df):
    uk = set(home_country(df).loc[lambda h: h == "United Kingdom"].index)
    r = df[df["is_cancellation"] & (df["stock_code"] == "85123A") & df["customer_id"].isin(uk)]
    return [(-r["quantity"].sum(),)]


@register("dev-036")
def _dev_036(df):
    k = _known(_sales(df))
    k = k[k["stock_code"] == "22423"]
    return rows(k.groupby(k["customer_id"].map(home_country(df)))["customer_id"].nunique())


@register("dev-037")
def _dev_037(df):
    s = _sales(df)
    s = s[in_range(s, "2011-01-01", "2012-01-01")]
    return rows(_top(s.groupby("country")["stock_code"].nunique(), 1))


@register("dev-038")
def _dev_038(df):
    fp = pd.to_datetime(first_purchase(df))
    ids = set(fp.index[(fp >= "2010-01-01") & (fp < "2011-01-01")])
    s = _known(_sales(df))
    s = s[in_range(s, "2011-01-01", "2012-01-01")]
    return [(s.loc[s["customer_id"].isin(ids), "customer_id"].nunique(),)]


@register("dev-039")
def _dev_039(df):
    s = _known(_sales(df))
    orders = s.groupby("customer_id")["invoice"].nunique()
    repeat = orders[orders > 1]
    return rows(repeat.groupby(home_country(df).reindex(repeat.index)).size())


@register("dev-040")
def _dev_040(df):
    k = _known(_sales(df))
    return rows(_top(k.groupby("customer_id")["stock_code"].nunique(), 5))


def crosscheck_all(
    engine_ro: Engine, clean_df: pd.DataFrame, questions: list[Question]
) -> list[str]:
    problems = []
    for q in questions:
        fn = CROSSCHECKS.get(q.id)
        if fn is None:
            continue
        sql_rows = run_reference(engine_ro, q.reference_sql)
        if not results_match(sql_rows, fn(clean_df), q.order_matters):
            problems.append(f"{q.id}: SQL result differs from pandas result")
    return problems


def check_crosscheck_coverage(questions: list[Question], registry=None) -> list[str]:
    """Problems with the crosscheck registry: too few, no joins coverage, stale keys."""
    registry = CROSSCHECKS if registry is None else registry
    ids = {q.id for q in questions}
    matched = [k for k in registry if k in ids]
    problems = []
    if len(matched) < 20:
        problems.append(
            f"crosscheck: fewer than 20 registered ids match a question ({len(matched)})"
        )
    for q in questions:
        if q.category == "joins" and q.id not in registry:
            problems.append(f"{q.id}: joins question has no crosscheck registered")
    for k in registry:
        if k not in ids:
            problems.append(f"{k}: stale crosscheck matches no question")
    return problems
