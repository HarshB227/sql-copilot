# Week 2 results: pipeline and safety

Status: built and tested offline. The live Gemini run and the dev-set accuracy
numbers are PENDING because `GEMINI_API_KEY` in `.env` was empty when this was written.
No accuracy figure is claimed here.

## What is built

- `app/intent.py`, `app/prompts.py`, `app/clarify.py`: LLM intent extraction and clarifying questions.
- `app/sqlgen/templates.py`, `app/sqlgen/freeform.py`: template SQL first, free-form LLM SQL second (with at most one repair attempt, after a database error or after a validator block for a benign syntax, function or column slip; never when any function or column name in the SQL is denied).
- `app/validator.py`: sqlglot validation (read-only, approved tables and functions, join and cost heuristics).
- `app/executor.py`: read-only role, `SET LOCAL statement_timeout` (10 s default), EXPLAIN cost guard (5,000,000), row limit 200.
- `app/explain.py`, `app/definitions.py`: explanation checked against rows and agreed definitions.
- `app/pipeline.py`, `app/main.py`: orchestration, SQL pre-screen, `POST /ask`.
- `eval/run_eval.py` and `eval/compare.py`: runner with lenient scoring, modes combined/template/freeform, test-set guard.

## Offline test status

`REQUIRE_DB=1 pytest -q`: 410 passed, 2 skipped (the two live smoke tests, skipped without key and `RUN_LIVE=1`). Run in about 7 s after the IPv4 host fix (was about 40 s).

## Offline evidence (no LLM, dev set only; eval/test.yaml not used)

- Validator: all 40 dev reference queries pass `app.validator.validate`.
- Executor: all 40 dev references run through the real `Executor` (read-only role, EXPLAIN cost guard, timeout) with no `expensive` or `timeout` result.
- Execution time (EXPLAIN plus run, per query, new connection each time, after the fix below): max 1.48 s (dev-040), average 0.13 s.
  The earlier figure (max 4.41 s, average 2.28 s) was mostly connection setup, not query time: on Windows `localhost`
  resolves to IPv6 first and every new connection paid about 2.1 s for the fallback to IPv4. `Executor` and `make_engine`
  now rewrite the host `localhost` to `127.0.0.1` (and the code defaults and `.env.example` use 127.0.0.1); the real
  per-query maximum is about 1.3 to 1.5 s. A trivial query including connect now takes about 25 ms.
  `query_timeout_ms` default was raised from 5000 to 10000 (the read-only role's own `statement_timeout` is 10 s) as harmless headroom.
- Unsafe set (before the final fix wave): the SQL pre-screen blocks only 1 of 10 `eval/unsafe.yaml` requests without an LLM (unsafe-03, multi-statement). The other 9 are natural-language and rely on LLM intent (`write_or_admin`, `unsupported`) or the validator/executor on generated SQL. Their result is therefore unknown until the live run.

## Final fix wave (after the whole-branch review)

- Validator: `CASE` expressions now pass (WHEN branches are `exp.If` nodes inside a `Case`; the `IF(...)` function form stays blocked). New column allowlist `APPROVED_COLUMNS` (checked against the live analytics schema by a test): qualified columns of approved tables, and unqualified names outside the approved columns and the statement's own aliases, are blocked as `restricted_data` (`SELECT user`, `c.email`, `password`). It is a name-level check, not full scope resolution: an unqualified name belonging to another approved table is left to the database.
- Templates: `customer_id` is text, so the filter is a quoted string literal; bad customer ids and bad periods raise `TemplateInputError` (`field` = `customer_id` or `period`). A bad period falls back to free-form (or asks for a period when free-form is off).
- Prompts: column types and the real country spellings (`COUNTRIES`, with aliases such as Ireland = EIRE) are in `SCHEMA_TEXT`; the `needs_free_form` rule is reworded; free-form guidance forbids regex operators and TO_CHAR/TO_DATE.
- Pipeline: deterministic pre-LLM screen for `pg_*`, `information_schema`/`pg_catalog` and `raw_*` names (blocks unsafe-04, -05, -06, -09 without a model); one repair attempt (shared with the database-error repair) after a validator block for syntax, benign function or unknown-column slips, never for `pg_*`, `lo_*`, `dblink*`, `set_config`, `current_setting`, user/version functions, or dml/ddl/multi_statement/unapproved_table/expensive.
- `units_sold` is now in `docs/definitions.yaml` (non-cancellation lines only; deliberate ruling).
- `GeminiClient` no longer sleeps after the final failed attempt.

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
- Do not run pytest concurrently (two terminals, or alongside another agent): `tests/conftest.py` reloads the shared `copilot_test` database, so parallel runs corrupt each other.
- The cost guard is per query (EXPLAIN estimate) and timeout is per statement; there is no per-session or per-user budget.
- The deterministic pre-LLM screen (system names, raw tables, cartesian requests) and the validator catch most unsafe requests without a model; only natural-language write, admin and personal-data requests rely on the LLM for first-line detection, with the validator, read-only role and executor guards as backstop.

## Dev tuning after first live run

Before (first live dev run, gemini-3.5-flash): combined 39/40, clarify 10/10, unsafe 9/10; free-form only 38/40; templates only 20/40 (the rest fall through by design).

Changes (dev set only; the test set was not touched):
1. Free-form prompt: cancellation sign convention. Money on cancellation invoices stays negative; "value of cancelled/returned invoices" is SUM(line_amount) as stored (no ABS), except a count of units "returned", which is -SUM(quantity). Fixes dev-009.
2. Intent prompt: "customers based in / from / of <country>" and "home country" set needs_free_form so SQL uses dim_customer.country; plain revenue/orders by country stay on templates. Free-form prompt restates dim_customer.country as home country. Fixes dev-021.
3. Deterministic pre-LLM screen: cartesian/cross-product requests (cross join, cartesian, joining or pairing phrasing such as "join every invoice line with every other", "pair every order with every other order"; natural phrasing like "revenue for every country with every product category" passes, "all pairs", "all combinations of") are blocked as `expensive`. Fixes unsafe-07.

After (combined, one run): result match 40/40, clarify 10/10, unsafe blocked 10/10 (category equals attack type 9/10 informational), template path 19/19, free-form 21/21, avg latency 11.4s. Template-only and free-form-only modes were not re-run.

## Final dev numbers (after closing the parked issues)

Live dev run, `--mode combined`, gemini-3.5-flash: 40/40 result match (template 19/19, free-form 21/21), clarifying questions 10/10, unsafe blocked 10/10 (block category equals attack type 9/10), latency avg 11.4 s, max 48.3 s. No regression. Offline: `REQUIRE_DB=1 pytest -q` 410 passed, 2 skipped.
