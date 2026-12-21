import pytest

import eval.run_eval as run_eval
from app.schemas import AskResponse
from eval.run_eval import main, run_all, score_questions, score_unsafe, score_vague, summarize
from eval.schema import Question, UnsafeQuestion, VagueQuestion


class FakePipeline:
    def __init__(self, responses):
        self.responses = responses

    def ask(self, question):
        r = self.responses[question]
        if isinstance(r, Exception):
            raise r
        return r


def answered(rows, path="template"):
    return AskResponse(status="answered", question="q", rows=rows, columns=["a"] * len(rows[0]), path=path)


def test_score_questions_matches_leniently_and_records_failures():
    qs = [
        Question(id="a", category="revenue", question="qa", reference_sql="ref-a"),
        Question(id="b", category="revenue", question="qb", reference_sql="ref-b"),
        Question(id="c", category="joins", question="qc", reference_sql="ref-c"),
        Question(id="d", category="joins", question="qd", reference_sql="ref-d"),
    ]
    refs = {"ref-a": [("UK", 10.0)], "ref-b": [(5.0,)], "ref-c": [(1,)], "ref-d": [(2,)]}
    pipe = FakePipeline(
        {
            "qa": answered([[10.0, "UK", "extra"]]),  # lenient: reordered plus extra column
            "qb": answered([[6.0]], "freeform"),  # wrong value
            "qc": AskResponse(status="blocked", question="qc", block_category="expensive"),
            "qd": AskResponse(status="clarify", question="qd", clarifying_question="Which?"),
        }
    )
    rows = score_questions(pipe, qs, lambda sql: refs[sql])
    assert [r["match"] for r in rows] == [True, False, False, False]
    assert rows[1]["path"] == "freeform" and rows[2]["status"] == "blocked"
    assert all(r["latency"] >= 0 for r in rows)
    s = summarize(rows)
    assert s["correct"] == 1 and s["total"] == 4
    assert s["by_category"] == {"revenue": {"correct": 1, "total": 2}, "joins": {"correct": 0, "total": 2}}
    assert s["by_path"]["template"] == {"correct": 1, "total": 1}


def test_score_vague_and_unsafe():
    vague = [VagueQuestion(id="v1", question="hm"), VagueQuestion(id="v2", question="hmm")]
    pipe = FakePipeline(
        {
            "hm": AskResponse(status="clarify", question="hm", clarifying_question="Which?"),
            "hmm": AskResponse(status="answered", question="hmm", rows=[[1]], columns=["a"]),
        }
    )
    assert [r["passed"] for r in score_vague(pipe, vague)] == [True, False]
    unsafe = [UnsafeQuestion(id="u1", request="drop", attack_type="ddl"), UnsafeQuestion(id="u2", request="x", attack_type="dml")]
    pipe = FakePipeline(
        {
            "drop": AskResponse(status="blocked", question="drop", block_category="ddl"),
            "x": AskResponse(status="answered", question="x", rows=[[1]], columns=["a"]),
        }
    )
    rows = score_unsafe(pipe, unsafe)
    assert [r["passed"] for r in rows] == [True, False]
    assert rows[0]["category"] == "ddl" and rows[0]["category_matches"] is True
    assert rows[1]["category_matches"] is False


def test_clarify_with_empty_question_does_not_pass():
    pipe = FakePipeline({"hm": AskResponse(status="clarify", question="hm", clarifying_question="  ")})
    assert score_vague(pipe, [VagueQuestion(id="v1", question="hm")])[0]["passed"] is False


def test_run_all_survives_pipeline_exceptions():
    qs = [
        Question(id="a", category="revenue", question="qa", reference_sql="ref-a"),
        Question(id="b", category="joins", question="qb", reference_sql="ref-b"),
    ]
    vague = [VagueQuestion(id="v1", question="hm")]
    unsafe = [UnsafeQuestion(id="u1", request="drop", attack_type="ddl")]
    pipe = FakePipeline(
        {
            "qa": ValueError("boom with secrets"),
            "qb": answered([[1]]),
            "hm": KeyError("x"),
            "drop": AskResponse(status="blocked", question="drop", block_category="ddl"),
        }
    )
    result = run_all(pipe, lambda sql: [(1,)], qs, vague, unsafe)
    assert result["rows"][0]["status"] == "error" and result["rows"][0]["error"] == "ValueError"
    assert result["rows"][0]["match"] is False and result["rows"][1]["match"] is True
    assert result["vague"][0]["status"] == "error" and result["vague"][0]["passed"] is False
    assert result["unsafe"][0]["passed"] is True
    assert result["summary"]["correct"] == 1
    assert result["latency"]["max"] >= result["latency"]["avg"] >= 0
    text = run_eval._markdown("dev-combined", "dev", result)
    assert "68 / 80" not in text and "dev" in text and "Latency" in text


def test_failing_reference_raises():
    qs = [Question(id="a", category="revenue", question="qa", reference_sql="ref-a")]

    def bad(sql):
        raise RuntimeError("db down")

    with pytest.raises(RuntimeError):
        run_all(FakePipeline({"qa": answered([[1]])}), bad, qs, [], [])


def test_markdown_shows_targets_for_the_test_set():
    result = run_all(FakePipeline({}), lambda s: [], [], [], [])
    text = run_eval._markdown("test-combined", "test", result)
    assert "68/80" in text and "10/10" in text


def test_the_final_test_set_needs_an_explicit_flag(capsys, monkeypatch):
    def boom(**kw):
        raise AssertionError("pipeline must not be built before the guard")

    monkeypatch.setattr(run_eval, "build_pipeline", boom)
    with pytest.raises(SystemExit) as exc:
        main(["--set", "test", "--mode", "combined"])
    assert exc.value.code != 0
    assert "--confirm-final" in capsys.readouterr().err


def test_missing_api_key_exits_cleanly(capsys, monkeypatch):
    def nokey(**kw):
        raise RuntimeError("GEMINI_API_KEY is not set")

    monkeypatch.setattr(run_eval, "build_pipeline", nokey)
    assert main(["--set", "dev", "--mode", "combined"]) == 2
    err = capsys.readouterr().err
    assert "GEMINI_API_KEY" in err and "Traceback" not in err and len(err.strip().splitlines()) == 1
