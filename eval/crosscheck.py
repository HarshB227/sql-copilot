"""Independent pandas answers for a sample of reference questions.

Each function takes the cleaned DataFrame (data.clean_pandas.clean_frame) and
returns rows in the same column order as the reference SQL. Register one per
question id. Entries are added as reference questions are written in Task 8.
"""
from collections.abc import Callable

import pandas as pd
from sqlalchemy import Engine

from eval.compare import results_match
from eval.schema import Question
from eval.validate_reference import run_reference

CROSSCHECKS: dict[str, Callable[[pd.DataFrame], list[tuple]]] = {}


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
