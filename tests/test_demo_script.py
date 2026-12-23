from scripts.demo import DEMO_STEPS, run


def test_demo_has_the_planned_beats():
    labels = [label for label, _ in DEMO_STEPS]
    assert labels == ["template answer", "free-form answer", "clarifying question",
                      "blocked write request", "blocked injection attempt"]


def test_run_posts_every_step_and_returns_responses():
    seen = []

    class Resp:
        def __init__(self, q): self.q = q
        def raise_for_status(self): pass
        def json(self): return {"status": "answered", "question": self.q, "answer": "x", "sql": "SELECT 1", "path": "template"}

    def fake_post(url, json, timeout):
        seen.append((url, json["question"]))
        return Resp(json["question"])

    out = run("http://127.0.0.1:8000", post=fake_post)
    assert [q for _, q in seen] == [q for _, q in DEMO_STEPS]
    assert all(url.endswith("/ask") for url, _ in seen) and len(out) == 5


def test_demo_questions_are_not_taken_from_the_frozen_test_set():
    from pathlib import Path
    from eval.schema import Question, load_questions
    test_questions = {q.question.strip().lower() for q in load_questions(Path("eval/test.yaml"), Question)}
    assert not any(q.strip().lower() in test_questions for _, q in DEMO_STEPS)
