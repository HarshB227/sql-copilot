"""Run every reference query as the read-only role and flag bad ones."""
from pathlib import Path

from sqlalchemy import Engine, text

from app.config import ROOT, settings
from app.db import make_engine
from eval.schema import Question, UnsafeQuestion, VagueQuestion, check_counts, load_questions


def run_reference(engine: Engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(sql)).fetchall()]


def validate_questions(engine: Engine, questions: list[Question]) -> list[str]:
    problems = []
    for q in questions:
        if "%" in q.reference_sql:
            problems.append(f"{q.id}: reference SQL contains a percent sign")
            continue
        try:
            rows = run_reference(engine, q.reference_sql)
        except Exception as exc:
            problems.append(f"{q.id}: query failed: {str(exc).splitlines()[0]}")
            continue
        if not rows:
            problems.append(f"{q.id}: returned no rows")
        elif all(v is None for row in rows for v in row):
            problems.append(f"{q.id}: returned only NULL values")
    return problems


def main() -> int:
    ev = Path(ROOT) / "eval"
    dev = load_questions(ev / "dev.yaml", Question)
    test = load_questions(ev / "test.yaml", Question)
    vague = load_questions(ev / "vague.yaml", VagueQuestion)
    unsafe = load_questions(ev / "unsafe.yaml", UnsafeQuestion)
    problems = check_counts(dev, test, vague, unsafe)
    ro = make_engine(settings.readonly_database_url)
    problems += validate_questions(ro, dev + test)
    for p in problems:
        print("PROBLEM:", p)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
