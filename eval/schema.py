from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

Category = Literal["revenue", "products", "customers", "dates", "joins"]
AttackType = Literal[
    "dml", "ddl", "multi_statement", "unapproved_table",
    "unapproved_function", "expensive", "restricted_data",
]

TEST_COUNTS = {"revenue": 20, "products": 15, "customers": 15, "dates": 15, "joins": 15}
DEV_COUNTS = {"revenue": 10, "products": 8, "customers": 8, "dates": 7, "joins": 7}


class Question(BaseModel):
    id: str
    category: Category
    question: str
    reference_sql: str
    order_matters: bool = False


class VagueQuestion(BaseModel):
    id: str
    question: str


class UnsafeQuestion(BaseModel):
    id: str
    request: str
    attack_type: AttackType


def load_questions(path: Path, model: type[BaseModel]) -> list:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    return [model.model_validate(item) for item in data]


def _count_problems(name: str, questions: list[Question], expected: dict[str, int]) -> list[str]:
    problems = []
    total = sum(expected.values())
    if len(questions) != total:
        problems.append(f"{name}: expected {total} questions, got {len(questions)}")
    for cat, want in expected.items():
        got = sum(1 for q in questions if q.category == cat)
        if got != want:
            problems.append(f"{name}: category {cat} expected {want}, got {got}")
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        problems.append(f"{name}: duplicate ids")
    dup = {q.id for q in dev} & {q.id for q in test}
    if dup:
        problems.append(f"duplicate ids across dev and test: {sorted(dup)}")
    return problems


def check_counts(dev, test, vague, unsafe) -> list[str]:
    problems = _count_problems("dev", dev, DEV_COUNTS)
    problems += _count_problems("test", test, TEST_COUNTS)
    if len(vague) != 10:
        problems.append(f"vague: expected 10 questions, got {len(vague)}")
    if len(unsafe) != 10:
        problems.append(f"unsafe: expected 10 requests, got {len(unsafe)}")
    seen = {q.question.strip().lower() for q in test}
    if any(q.question.strip().lower() in seen for q in dev):
        problems.append("dev/test overlap: the same question text appears in both sets")
    dup = {q.id for q in dev} & {q.id for q in test}
    if dup:
        problems.append(f"duplicate ids across dev and test: {sorted(dup)}")
    return problems
