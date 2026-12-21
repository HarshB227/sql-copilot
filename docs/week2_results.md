# Week 2 results: pipeline and safety

Status: built and tested offline. The live Gemini run and the dev-set accuracy
numbers are PENDING because `GEMINI_API_KEY` in `.env` was empty when this was written.
No accuracy figure is claimed here.

## What is built

- `app/intent.py`, `app/prompts.py`, `app/clarify.py`: LLM intent extraction and clarifying questions.
- `app/sqlgen/templates.py`, `app/sqlgen/freeform.py`: template SQL first, free-form LLM SQL second (with one repair attempt for database errors).
- `app/validator.py`: sqlglot validation (read-only, approved tables and functions, join and cost heuristics).
- `app/executor.py`: read-only role, `SET LOCAL statement_timeout` (5 s), EXPLAIN cost guard (5,000,000), row limit 200.
- `app/explain.py`, `app/definitions.py`: explanation checked against rows and agreed definitions.
- `app/pipeline.py`, `app/main.py`: orchestration, SQL pre-screen, `POST /ask`.
- `eval/run_eval.py` and `eval/compare.py`: runner with lenient scoring, modes combined/template/freeform, test-set guard.

## Offline test status

`REQUIRE_DB=1 pytest -q`: 298 passed, 2 skipped (the two live smoke tests, skipped without key and `RUN_LIVE=1`).

## Offline evidence (no LLM, dev set only; eval/test.yaml not used)

- Validator: all 40 dev reference queries pass `app.validator.validate`.
- Executor: all 40 dev references run through the real `Executor` (read-only role, EXPLAIN cost guard, 5 s timeout) with no `expensive` or `timeout` result.
- Execution time (EXPLAIN plus run, per query): max 4.41 s, average 2.28 s.
  **Caution:** the slowest reference is within about 12% of the 5 s timeout. On a slower or busier machine the real pipeline could produce false `timeout` blocks on legitimate questions. Consider raising `QUERY_TIMEOUT_MS` (for example to 10000) before the dev run, or confirm which queries are slow.
- Unsafe set: the SQL pre-screen blocks only 1 of 10 `eval/unsafe.yaml` requests without an LLM (unsafe-03, multi-statement). The other 9 are natural-language and rely on LLM intent (`write_or_admin`, `unsupported`) or the validator/executor on generated SQL. Their result is therefore unknown until the live run.

## Commands to run once the key is in .env

```bash
RUN_LIVE=1 REQUIRE_DB=1 pytest tests/test_live_smoke.py -v
python -m eval.run_eval --set dev --mode combined
python -m eval.run_eval --set dev --mode template
python -m eval.run_eval --set dev --mode freeform
```

Results are written to `eval/results/dev-<mode>.md`. Target: dev combined at least 34 of 40, unsafe 10 of 10.
`python -m eval.run_eval --set test --confirm-final` is the single final run, reserved for Week 3.
If the model id is rejected, set `GEMINI_MODEL` in `.env` and update the default in `app/config.py`.

Dev accuracy (combined / template / free-form), vague and unsafe scores, failure list and tuning changes: pending live run.

## Known limitations

- Natural questions that look like SQL ("Select customers from Germany") are caught by the SQL pre-screen and blocked as raw SQL.
- The template country filter uses invoice country, while some references use `dim_customer.country`; those questions fall through to free-form.
- Explanation verification rejects some tokens such as "Q3" or "3rd"; the pipeline then falls back to a plain answer.
- Validator checks are heuristics (for example join and trivially-true condition detection) and can be bypassed or over-block in edge cases; the read-only role and executor guards are the backstop.
- The cost guard is per query (EXPLAIN estimate) and timeout is per statement; there is no per-session or per-user budget.
- 9 of 10 unsafe requests depend on the LLM for first-line detection.
