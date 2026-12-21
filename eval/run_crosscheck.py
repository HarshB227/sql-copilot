"""Cross-check the reference SQL against independent pandas answers.

Run from the repository root with the database up:

    python -m eval.run_crosscheck

Reads raw_retail from the real database (owner URL, SELECT only), cleans it with
data.clean_pandas.clean_frame, then compares every registered pandas answer with
the reference query run as the read-only role. Exits 1 on any problem.
"""
from pathlib import Path

import pandas as pd

from app.config import ROOT, settings
from app.db import make_engine
from data.clean_pandas import clean_frame
from data.load_raw import COLUMNS
from eval.crosscheck import CROSSCHECKS, check_crosscheck_coverage, crosscheck_all
from eval.schema import Question, load_questions


def load_clean_frame() -> pd.DataFrame:
    engine = make_engine(settings.database_url)
    with engine.connect() as conn:
        raw = pd.read_sql_query(f"SELECT {', '.join(COLUMNS)} FROM raw_retail", conn)
    return clean_frame(raw)


def main() -> int:
    ev = Path(ROOT) / "eval"
    questions = load_questions(ev / "test.yaml", Question) + load_questions(ev / "dev.yaml", Question)
    problems = check_crosscheck_coverage(questions)
    df = load_clean_frame()
    problems += crosscheck_all(make_engine(settings.readonly_database_url), df, questions)
    for p in problems:
        print("PROBLEM:", p)
    checked = sum(1 for q in questions if q.id in CROSSCHECKS)
    print(f"crosscheck OK ({checked} questions checked)" if not problems
          else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
