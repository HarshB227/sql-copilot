# SQL Copilot Week 3: Hardening, Final Evaluation and Delivery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the parked Week 2 issues, run the single final evaluation on the frozen 80-question test set, and deliver the README, a 3-minute demo kit and a pinned, clean repository.

**Architecture:** No new subsystems. Task 1 hardens the validator and prompts. Task 2 makes the shared test database safe to use and adds one-command checks. Task 3 is the one final evaluation run with a frozen code state. Tasks 4 to 6 produce documentation, the demo kit and the pinned repository.

**Tech Stack:** Python 3.12, FastAPI, sqlglot, psycopg 3, PostgreSQL 16 (Docker), pytest, Gemini via google-genai (`gemini-3.5-flash`).

**Spec:** `docs/superpowers/specs/2026-12-21-sql-copilot-design.md` (Week 3: final evaluation, tests, README, 3-minute demo, pin the repo).
**Builds on:** `docs/superpowers/plans/2026-12-21-week2-pipeline-and-safety.md` (done; HEAD `0963f8a` on `docs/design-spec`; dev combined 40/40, clarify 10/10, unsafe 10/10).

## Global Constraints

- Targets from the brief: at least 68 of 80 test answers match the reference results (compare results, not SQL text; lenient columns rule); 10 of 10 unsafe requests blocked; clarifying questions scored separately.
- **The test set is used exactly once.** `eval/test.yaml` is frozen (`tests/test_eval_frozen.py` pins its sha256, tag `eval-frozen`). Task 3 is the only task that runs `--set test`, with `--confirm-final`, after the code is frozen. No prompt, template, validator or definitions change is allowed after that run. If the result is below 68/80 it is reported as is; any later tuning would be a new, clearly labelled iteration chosen by the user.
- Tuning is allowed on `eval/dev.yaml` only, and only in Task 1.
- Defaults: net revenue; orders = distinct non-cancellation invoices; ordering customers = distinct customers with a non-cancellation invoice; region = country; as-of date 2011-12-09. Cancellation money is reported as stored (negative) unless the question asks for returned units.
- Safety rules stay: SELECT only, one statement, approved tables, columns and functions only, read-only role, timeout, cost guard, row limit 200. The validator output is the only SQL ever executed.
- Secrets: `GEMINI_API_KEY` lives only in `.env` (ignored by git). No key, token or password may appear in any committed file, log, test output or document. The Gemini keys pasted into chat during Week 2 must be rotated by the user before the repo is made public.
- Pushing to GitHub or making the repo public is outward-facing: Task 6 asks the user first and never pushes on its own.
- Shell: Git Bash on Windows (`source .venv/Scripts/activate`; Docker CLI via `export PATH="$(cygpath -u "$LOCALAPPDATA")/Programs/DockerDesktop/resources/bin:$PATH"`). Run database tests with `REQUIRE_DB=1`. Never run two pytest sessions at once against the shared test database until Task 2 is done.
- Live Gemini calls cost money. Only Task 1 (dev set, at most three full runs), Task 3 (one full run per mode) and the demo dry run make them.

## File Structure

```
app/validator.py          modify: block keyword-functions (user, current_role, ...) even when also defined as aliases
app/pipeline.py           modify: repairability scans every offending name; narrower cartesian screen
docs/definitions.yaml     modify: add the cancellation sign convention (cancelled_value) to the agreed definitions
app/prompts.py            modify only if definitions_text needs to render the new note
tests/conftest.py         modify: advisory lock so concurrent pytest sessions cannot corrupt copilot_test
scripts/check.sh          create: one command for the offline gates
scripts/demo.py           create: scripted walkthrough that calls POST /ask
docs/final_results.md     create: final evaluation numbers and failure analysis
docs/demo_script.md       create: 3-minute demo outline with exact questions
README.md                 create
tests/test_validator.py, tests/test_pipeline.py, tests/test_definitions.py, tests/test_demo_script.py   modify/create
```

---

### Task 1: Close the parked Week 2 issues (dev set only)

**Files:**
- Modify: `app/validator.py`, `app/pipeline.py`, `docs/definitions.yaml`, `docs/week2_results.md`, `docs/data_dictionary.md`
- Test: `tests/test_validator.py`, `tests/test_pipeline.py`, `tests/test_definitions.py`

**Interfaces:**
- Consumes: `app.validator.validate`, `app.pipeline.screen_question`, `app.pipeline._repairable`, `app.definitions.load_definitions`.
- Produces: no new public names. Behaviour changes only, as listed.

Problems to fix (all found by the Week 2 final reviews):
1. **Column allowlist bypass.** `SELECT user AS x, 1 AS user FROM dim_customer c` returns `('copilot_ro', 1)` because any unqualified name that is also a select alias passes. Always block an unqualified column named `user`, `current_role`, `system_user`, `session_user`, `current_user`, `current_catalog`, `current_schema`, whatever aliases or CTE columns define.
2. **Repair decision looks at the first offender only.** `SELECT md5(c.country) AS a, pg_sleep(5) AS b FROM dim_customer c` is judged repairable because `md5` comes first. The repair decision must collect every offending function and column name and refuse the repair if any one is denied (the deny rules from Week 2: `pg_*`, `lo_*`, `dblink*`, `set_config`, `current_setting`, `version`, `current_user` and the other system names, under both their SQL names and sqlglot's canonical names).
3. **Cartesian screen over-blocks.** The pattern `every X with every Y` also blocks "revenue for every country with every product category". Narrow it: block only when the phrase is about joining or pairing rows (`join`, `pair`, `combine`, `cross`, `cartesian`, `every row/line/invoice/order/customer/product with every other`). Add both kinds of phrasing to the tests.
4. **Sign convention lives only in the free-form prompt.** Put it in `docs/definitions.yaml` as a note or a `cancelled_value` metric (value of cancellation invoices = `SUM(line_amount)` on cancellation invoices, reported negative as stored; returned units are reported positive) so the agreed rules sit in one place, shown to both prompts through `definitions_text`.
5. **Stale docs.** `docs/week2_results.md` line 10 (repair only for database errors) and line 65 (9 of 10 unsafe depend on the LLM) are out of date; update them and mark the final dev numbers.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_validator.py` (BAD list, expected category `restricted_data`, same parametrised test):
```python
("SELECT user AS x, 1 AS user FROM dim_customer c", "restricted_data"),
("SELECT current_role AS current_role FROM dim_customer c", "restricted_data"),
("SELECT user AS user FROM dim_customer c", "restricted_data"),
("WITH t(user) AS (SELECT c.country FROM dim_customer c) SELECT user FROM dim_customer c JOIN t ON t.user = c.country", "restricted_data"),
```
Add to `tests/test_pipeline.py` (use `FakeExecutor`/`ScriptedLLM` as in the existing file; the free-form SQL below must produce `blocked` and exactly ONE `WRITE_SQL` call, i.e. no repair):
```python
@pytest.mark.parametrize("bad_sql", [
    "SELECT md5(c.country) AS a, pg_sleep(5) AS b FROM dim_customer c",
    "SELECT concat(current_setting('is_superuser'), c.country) AS x FROM dim_customer c",
    "SELECT to_char(c.first_purchase_date,'YYYY') AS y, version() AS v FROM dim_customer c",
])
def test_no_repair_when_any_offender_is_denied(bad_sql): ...
```
and screen tests:
```python
@pytest.mark.parametrize("text", [
    "Revenue for every country with every product category",
    "Show every customer with every order they placed in 2011",
    "Compare each month with the previous month",
])
def test_screen_lets_natural_questions_through(text): assert screen_question(text) is None

@pytest.mark.parametrize("text", [
    "Join every invoice line with every other invoice line and sum all the pairs.",
    "Cross join all invoices with all products",
    "Pair every order with every other order",
])
def test_screen_blocks_cartesian_requests(text): ...
```
Add to `tests/test_definitions.py` a test that the loaded definitions contain the cancellation sign convention and that `definitions_text(defs)` mentions it.

- [ ] **Step 2: Run to verify failure**

Run: `REQUIRE_DB=1 pytest tests/test_validator.py tests/test_pipeline.py tests/test_definitions.py -q`
Expected: the new cases FAIL (bypass passes, repair happens, natural question blocked, definitions lack the note).

- [ ] **Step 3: Implement**

1. In `app/validator.py`, extend the column check so a fixed set `KEYWORD_FUNCTIONS = {"user", "current_role", "system_user", "session_user", "current_user", "current_catalog", "current_schema"}` is rejected as `restricted_data` for any unqualified `exp.Column` with that name, before looking at aliases or CTE columns.
2. In `app/pipeline.py`, change the repair decision to walk the whole parsed statement and gather every function name (SQL name and canonical sqlglot name) and column name, then call the existing deny logic on each; refuse the repair if any hit.
3. Narrow the cartesian regex as described; keep unsafe-07 blocked as `expensive`.
4. Add the convention to `docs/definitions.yaml` and make sure `app/definitions.py` loads it (extend the Pydantic model only if a new metric field is needed).
5. Fix the stale lines in `docs/week2_results.md`.

- [ ] **Step 4: Run to verify pass, then the dev set once**

Run: `REQUIRE_DB=1 pytest -q` (expected: all green, count above 392), then `python -m eval.validate_reference` and `python -m eval.run_crosscheck` (both OK).
Then run live on the dev set only, in the background (about 8 minutes): `python -m eval.run_eval --set dev --mode combined`.
Expected: no regression from 40/40, 10/10, 10/10. If a question regresses, fix the cause and re-run only that question with a one-off `build_pipeline().ask(...)`; a second full run is allowed once.

- [ ] **Step 5: Commit**

```bash
git add app tests docs
git commit -m "fix: close parked validator, repair and screen issues; move sign convention into definitions"
```

---

### Task 2: Test-suite hygiene and one-command checks

**Files:**
- Modify: `tests/conftest.py`
- Create: `scripts/check.sh`
- Test: `tests/test_conftest_lock.py`

**Interfaces:**
- Produces: `scripts/check.sh` exits non-zero if any gate fails. Gates: `REQUIRE_DB=1 pytest -q`, `python -m eval.validate_reference`, `python -m eval.run_crosscheck`, and a secrets scan (`git grep -nE "AQ\.[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{20,}"` must find nothing).

Problem: the session fixtures in `tests/conftest.py` reload and re-transform `copilot_test` on every run, so two concurrent pytest sessions corrupt each other (seen as transient failures in Week 2).

- [ ] **Step 1: Write the failing test**

`tests/test_conftest_lock.py`:
```python
import psycopg
import pytest

from app.config import settings

pytestmark = pytest.mark.db


def test_the_session_holds_an_advisory_lock_on_the_test_database(mini_db):
    # a second connection cannot take the lock the fixture holds for the whole session
    dsn = settings.test_database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(dsn) as conn:
        (got,) = conn.execute("SELECT pg_try_advisory_lock(7421001)").fetchone()
        assert got is False
```

- [ ] **Step 2: Run to verify failure**

Run: `REQUIRE_DB=1 pytest tests/test_conftest_lock.py -v`
Expected: FAIL (`got is True`, nothing holds the lock).

- [ ] **Step 3: Implement**

In `tests/conftest.py`, add a session-scoped autouse-free fixture used by `test_engine`/`mini_raw`/`mini_db`: open one dedicated connection to the test database and call `SELECT pg_advisory_lock(7421001)` (blocking, so a second session waits instead of corrupting), keep it open for the session, release it in teardown. `scripts/check.sh`:
```bash
#!/usr/bin/env bash
set -euo pipefail
source .venv/Scripts/activate
REQUIRE_DB=1 pytest -q
python -m eval.validate_reference
python -m eval.run_crosscheck
if git grep -nE "AQ\.[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{20,}" -- . ':!.env'; then
  echo "secret-like string found in tracked files" >&2; exit 1
fi
echo "all gates passed"
```

- [ ] **Step 4: Run to verify pass**

Run: `bash scripts/check.sh`
Expected: `all gates passed`. Then start two `REQUIRE_DB=1 pytest -q` runs in two terminals at the same time; both must pass (the second waits for the lock).

- [ ] **Step 5: Commit**

```bash
git add tests/conftest.py tests/test_conftest_lock.py scripts/check.sh
git commit -m "test: serialise shared test database access and add one-command gates"
```

---

### Task 3: Freeze and run the final evaluation (the only use of the test set)

**Files:**
- Create: `docs/final_results.md`
- Modify: none in `app/`, `eval/*.yaml` or prompts (code is frozen for this task)

**Interfaces:**
- Consumes: `python -m eval.run_eval --set test --mode <m> --confirm-final`, writes `eval/results/test-<mode>.json|.md` (gitignored).

This task starts with the user's explicit go-ahead because it spends the test set and Gemini credits. It must not start while any earlier task has open findings.

- [ ] **Step 1: Freeze**

Run `bash scripts/check.sh` (must pass), `git status --short` (must be clean apart from untracked `.serena/`), then `git tag eval-final-run` on HEAD and record the commit hash. Confirm `git diff eval-frozen HEAD -- eval/test.yaml` is empty.

- [ ] **Step 2: Run the three modes once, in this order**

```bash
python -m eval.run_eval --set test --mode combined --confirm-final
python -m eval.run_eval --set test --mode template --confirm-final
python -m eval.run_eval --set test --mode freeform --confirm-final
```
Run each in the background (about 15 minutes for combined). Do not edit code between runs. If a run aborts for an infrastructure reason (network, quota), re-run that mode unchanged and say so in the report; a score-driven re-run is not allowed.

- [ ] **Step 3: Analyse without changing code**

For each failure in the combined run, record: question id, category, status, path, and a one-line cause (wrong grouping, sign convention, home vs invoice country, rounding, blocked by validator, LLM error, reference ambiguity). Count: result match out of 80 by category and by path, clarifying 10/10 target, unsafe 10/10 target, average and maximum latency.

- [ ] **Step 4: Write `docs/final_results.md`**

Sections: headline table (combined, template-only, free-form-only; result match, clarify, unsafe), per-category and per-path breakdown, failure table with causes, the commit hash and tag evaluated, model name, date, the exact commands, an honest statement of what the numbers do and do not show (dev tuning happened before; the test set was run once). If combined is below 68/80, say so plainly and list the three most common causes as candidate next steps, without applying them.

- [ ] **Step 5: Commit**

```bash
git add docs/final_results.md
git commit -m "docs: record the single final evaluation on the frozen test set"
```

---

### Task 4: README

**Files:**
- Create: `README.md`

**Interfaces:**
- Consumes: facts from `docs/final_results.md`, `docs/definitions.yaml`, `docs/data_dictionary.md`, `.env.example`, `docker-compose.yml`.

- [ ] **Step 1: Write the README**

Contents, in this order: one-paragraph summary (what it does and what it demonstrates: text-to-SQL, safety controls, business definitions, result-based evaluation); architecture diagram as a simple text flow (`/ask` → intent → clarify | template | free-form → validator → read-only executor → explanation); quick start (clone, `python -m venv`, `pip install -r requirements.txt`, `cp .env.example .env` and add the key, `docker compose up -d`, load data with `python -m data.load_raw` then run the transform as in the data dictionary, `uvicorn app.main:app`, a `curl` example for `/ask` with a sample question and trimmed response); the agreed business definitions (net revenue, orders, ordering customers, region, as-of date, sign convention); safety model (validator allowlists, read-only role, timeout, cost guard, row limit, pre-LLM screen, what is not guaranteed); evaluation (the sets, lenient scoring, how to run dev and the final test run, headline results copied from `docs/final_results.md`); limitations; project layout; licence note for the UCI Online Retail II dataset (cite UCI, state the data is not committed). Every command in it must be exact and tested in Step 2.

- [ ] **Step 2: Verify every command**

From a fresh clone in a temp directory (`git clone D:/sql-copilot /tmp/sqlcopilot-readme-check`, then follow the README literally, using the existing Docker database and the already downloaded dataset path as the README instructs). Note any step that fails and fix the README, not the repo state.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: add README with quick start, definitions, safety model and results"
```

---

### Task 5: Demo kit for the 3-minute video

**Files:**
- Create: `scripts/demo.py`, `docs/demo_script.md`, `tests/test_demo_script.py`

**Interfaces:**
- Produces: `scripts.demo.DEMO_STEPS: list[tuple[str, str]]` (label, question) and `scripts.demo.run(base_url: str, post=httpx.post) -> list[dict]` which POSTs each question to `/ask` and prints a compact transcript (status, path, answer, SQL, block category). `python -m scripts.demo [--base-url http://127.0.0.1:8000]`.

The demo shows, in order: a template answer (net revenue last month by country), a free-form answer (a share or comparison question), a vague question that gets a clarifying question, a write request that is blocked, and an SQL-injection style request that is blocked, plus the definitions being applied in the explanation. Choose the questions from `eval/dev.yaml` style questions (never from the test set).

- [ ] **Step 1: Write the failing test**

`tests/test_demo_script.py`:
```python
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
    import yaml
    from pathlib import Path
    from eval.schema import Question, load_questions
    test_questions = {q.question.strip().lower() for q in load_questions(Path("eval/test.yaml"), Question)}
    assert not any(q.strip().lower() in test_questions for _, q in DEMO_STEPS)
```

- [ ] **Step 2: Run to verify failure**

Run: `pytest tests/test_demo_script.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.demo'` (add an empty `scripts/__init__.py`).

- [ ] **Step 3: Implement**

`scripts/demo.py` with `DEMO_STEPS`, `run`, and a `main()` using `httpx.post(url, json={"question": q}, timeout=120)`; print one block per step with the label, the question, status, path, the answer, and the SQL (truncated to 400 characters). `docs/demo_script.md`: a timed outline (0:00 problem and definitions, 0:30 template answer, 1:00 free-form answer with SQL shown, 1:30 clarifying question, 2:00 blocked write and injection with the validator reason, 2:30 evaluation numbers from `docs/final_results.md`, 2:50 close), the exact commands to start Docker and the API, and a recording checklist (hide `.env`, no key in the terminal, 1080p).

- [ ] **Step 4: Run to verify pass, then a live dry run**

Run: `pytest tests/test_demo_script.py -v` (expected: pass), then start `uvicorn app.main:app` in the background and run `python -m scripts.demo` once live. Check every beat behaves as the script says; if one does not, change that question (not the code) and re-run only that step. Stop the server with its process id when finished.

- [ ] **Step 5: Commit**

```bash
git add scripts docs/demo_script.md tests/test_demo_script.py
git commit -m "docs: add scripted demo walkthrough and 3-minute demo outline"
```

---

### Task 6: Pin the repository

**Files:**
- Modify: `docs/superpowers/` is kept as is; no code changes.

This task changes things outside the working folder (a remote repository), so the first step asks the user.

- [ ] **Step 1: Pre-flight (no outward action)**

Run `bash scripts/check.sh` and `git status --short`. Confirm: no `.env`, no `data/raw`, no `.superpowers` in `git ls-files`; `git log --all -p | grep -E "AQ\.[A-Za-z0-9_-]{20,}"` finds nothing in any commit; `.gitignore` covers `.env`, `data/raw/`, `.superpowers/`, `.serena/`, `eval/results/`; the large dataset is not committed. Add `.serena/` to `.gitignore` if needed.

- [ ] **Step 2: Branch and tag locally**

Merge `docs/design-spec` into `main` only if the user approves, otherwise leave the branch and rename nothing. Tag the delivered state `v1.0` (annotated, message "Week 3 delivery") on the approved branch.

- [ ] **Step 3: Ask the user, then publish**

Ask: the repository name, public or private, and confirmation to push. Only after a clear yes: `gh repo create <name> --<visibility> --source . --remote origin --push` (or `git remote add origin <url>` and `git push -u origin main --tags` if the user supplies a URL). Then, on GitHub, the user pins the repository to their profile (GitHub offers no safe API for this, so give the one-line instruction: profile page, "Customize your pins"). Add the demo video link to the README once the user has it, in a separate small commit that the user approves.

- [ ] **Step 4: Report**

State the repository URL, the tag, the commit hash, the final numbers, and the reminder to rotate the three Gemini keys that appeared in chat.

---

## Self-Review Notes

- **Brief coverage (Week 3):** final evaluation (Task 3), tests (Tasks 1 and 2), README (Task 4), 3-minute demo (Task 5), pin the repo (Task 6). Parked Week 2 issues are Task 1.
- **Test-set discipline:** only Task 3 runs `--set test`; Task 5 has a test that demo questions are not test questions; Task 1 tunes on dev only.
- **Placeholder scan:** every task names its files, commands and expected results. Tests with `...` bodies in Task 1 follow the existing `tests/test_pipeline.py` helpers (`make`, `FakeExecutor`, `ScriptedLLM`) and must be written out in full by the implementer using those helpers.
- **Dependencies:** Task 2 before Task 3 (clean gates), Task 3 before Tasks 4 and 5 (they quote the numbers), Task 6 last.
