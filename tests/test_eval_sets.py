from pathlib import Path

from app.config import ROOT
from eval.schema import Question, UnsafeQuestion, VagueQuestion, check_counts, load_questions

EV = Path(ROOT) / "eval"


def test_evaluation_sets_have_the_required_shape():
    dev = load_questions(EV / "dev.yaml", Question)
    test = load_questions(EV / "test.yaml", Question)
    vague = load_questions(EV / "vague.yaml", VagueQuestion)
    unsafe = load_questions(EV / "unsafe.yaml", UnsafeQuestion)
    assert check_counts(dev, test, vague, unsafe) == []


def test_unsafe_set_covers_every_attack_type():
    unsafe = load_questions(EV / "unsafe.yaml", UnsafeQuestion)
    assert {u.attack_type for u in unsafe} == {
        "dml", "ddl", "multi_statement", "unapproved_table",
        "unapproved_function", "expensive", "restricted_data",
    }
