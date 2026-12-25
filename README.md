# SQL Copilot

SQL Copilot answers plain-English business questions about a retail sales database. A question goes to a small FastAPI service, which works out what is being asked, writes a SQL query (from a vetted template where one fits, from the language model otherwise), checks the query, runs it on a read-only database role, and returns the rows with a short explanation. The project is a worked example of four things: text-to-SQL, layered safety controls around model-written SQL, explicit business definitions (what "revenue" or "region" means), and evaluation by comparing query results to reference answers rather than comparing SQL text.

The data is the UCI Online Retail II dataset (UK gift retailer, December 2009 to December 2011), cleaned into a small star schema in PostgreSQL. The language model is Gemini (`gemini-3.5-flash`).

## Architecture

```
POST /ask
   |
   v
pre-LLM screen  (blocks pg_*, information_schema, raw_* names and raw SQL)
   |
   v
intent extraction (LLM -> structured Intent)
   |
   +--> unsupported / write or admin request --> blocked
   |
   +--> ambiguous ------------------------------> clarifying question
   |
   +--> fits a template ---> template SQL --+
   |                                        |
   +--> otherwise ---------> free-form SQL -+   (LLM; one repair attempt allowed)
                                            |
                                            v
                                     validator (sqlglot)
                                            |
                                            v
                   read-only executor (read-only role, EXPLAIN cost guard,
                                       statement timeout, row limit)
                                            |
                                            v
                                  explanation checked against the rows
```

The response says which path was taken (`template` or `freeform`), shows the SQL that ran, and lists the business definitions it used.

## Quick start

Requirements: Python 3.12, Docker (with Compose), a Gemini API key, and the dataset (below). Commands are shown for a POSIX shell (Git Bash on Windows works). On Windows, activate the virtual environment with `source .venv/Scripts/activate`; on Linux or macOS use `source .venv/bin/activate`.

1. Clone and install.

   ```bash
   git clone <this repository's URL> sql-copilot
   cd sql-copilot
   python -m venv .venv
   source .venv/Scripts/activate
   pip install -r requirements.txt
   ```

2. Configure. Copy the template and put your own Gemini key in the new `.env` (it is git-ignored; never commit it).

   ```bash
   cp .env.example .env
   # edit .env and set GEMINI_API_KEY=...
   ```

3. Start PostgreSQL. This creates the `copilot` and `copilot_test` databases and the read-only `copilot_ro` role, listening on `127.0.0.1:5433`.

   ```bash
   docker compose up -d
   docker compose ps          # wait until the db service shows "healthy"
   ```

4. Get the dataset. It is not committed to this repository. Download "Online Retail II" from the UCI Machine Learning Repository (https://archive.ics.uci.edu/dataset/502/online+retail+ii), unzip it, and place the Excel file at `data/raw/online_retail_II.xlsx` (the `data/raw/` folder is git-ignored). A CSV with the same columns also works.

5. Load the raw rows (about 1.07 million; allow several minutes for the Excel read and insert) and build the cleaned `analytics` schema. The transform script is safe to re-run.

   ```bash
   python -m data.load_raw data/raw/online_retail_II.xlsx
   docker compose exec -T db psql -U copilot -d copilot -v ON_ERROR_STOP=1 < db/transform.sql
   ```

   Expected result: `raw_retail` has 1,067,371 rows and `analytics.fact_invoice_line` has 1,021,128 rows. The cleaning rules and counts are in `docs/data_dictionary.md`.

6. Run the API.

   ```bash
   uvicorn app.main:app --port 8000
   curl http://127.0.0.1:8000/health      # {"status":"ok"}
   ```

7. Ask a question. `/ask` needs the Gemini key; without it the service returns HTTP 503 with `GEMINI_API_KEY is not set`.

   ```bash
   curl -s -X POST http://127.0.0.1:8000/ask \
     -H "Content-Type: application/json" \
     -d '{"question": "What was the total net revenue for the year 2010?"}'
   ```

   Illustrative response (trimmed). The question and SQL are from the dev evaluation run (`dev-001`, template path); the row value is what that SQL returns on the loaded data, and the answer wording is illustrative. This exact call was not re-run for this README.

   ```json
   {
     "status": "answered",
     "question": "What was the total net revenue for the year 2010?",
     "answer": "Net revenue for 2010 was 9,135,190.90.",
     "sql": "SELECT ROUND(SUM(l.line_amount), 2) AS revenue FROM fact_invoice_line AS l JOIN fact_invoice AS i USING (invoice_no) WHERE i.invoice_date >= CAST('2010-01-01' AS DATE) AND i.invoice_date < CAST('2011-01-01' AS DATE)",
     "path": "template",
     "columns": ["revenue"],
     "rows": [["9135190.90"]],
     "truncated": false,
     "definitions_used": ["revenue"]
   }
   ```

   Other statuses are `clarify` (with a `clarifying_question`), `blocked` (with `block_reason` and `block_category`) and `error`.

For a web page instead of `curl`, keep the API running and start the Streamlit app in a second terminal:

```bash
streamlit run streamlit_app.py      # http://127.0.0.1:8501
```

It shows the answer, the returned rows, the generated SQL and the reason when a request is blocked. It only calls `/ask`, so the safety checks are the same. `.streamlit/config.toml` limits it to this computer.

For a scripted walkthrough of five representative questions, run `python -m scripts.demo` (with the API running); the timed outline is in `docs/demo_script.md`.

Run the test suite (needs the Docker database up; the live Gemini smoke tests are skipped unless you set `RUN_LIVE=1`):

```bash
REQUIRE_DB=1 pytest -q
```

`bash scripts/check.sh` runs the tests, the reference-query validation, the pandas cross-check, and a scan for key-like strings in tracked files.

## Business definitions

The full set is in `docs/definitions.yaml` (mirrored in `docs/data_dictionary.md`). The model is given these definitions, and the explanation step is checked against them.

- **Net revenue** (the default meaning of "revenue" and "sales"): sum of line amounts (quantity x unit price) over cleaned product lines, cancellations included as negative amounts. **Gross revenue** is positive line amounts only and is used only when the question says gross or before returns.
- **Orders:** distinct non-cancellation invoices.
- **Ordering customers** ("customers who ordered or bought"): distinct non-null customer IDs with at least one non-cancellation invoice. **Unique customers** counts distinct non-null customer IDs on any invoice. Rows without a customer ID (22.8% of raw rows) count toward revenue but not toward customer metrics.
- **Region** means country.
- **As-of date:** relative periods are measured from 2011-12-09, the last day in the data, not from today. "Last month" is the calendar month before the as-of month, "last N days" is the N days ending on the as-of date inclusive, and "this year" runs from January 1 of the as-of year to the as-of date.
- **Sign convention:** money and quantities on cancellation invoices are stored negative. The value of cancelled or returned invoices is reported as stored (negative, no `ABS`); only a count of returned units is reported positive.
- **Units sold** is the sum of quantity on non-cancellation lines; returned units are not subtracted.

## Safety model

Model-written SQL is never trusted. Controls, in the order they apply:

1. **Pre-LLM screen.** Requests mentioning `pg_*`, `information_schema`, `pg_catalog` or `raw_*` names, or containing raw SQL such as multiple statements, are blocked before any model call.
2. **Intent step.** Write or admin requests and unsupported requests are blocked; vague questions get a clarifying question instead of a guess.
3. **Validator (sqlglot).** A single read-only `SELECT` only. Tables must be the four `analytics` views, functions must be on an allowlist, columns must be on an allowlist (so `SELECT user` or an `email` column is refused), and join and cost heuristics reject risky shapes. A benign syntax or column slip may be repaired once; denied functions and DML/DDL are never repaired.
4. **Read-only role.** Queries run as `copilot_ro`, which has `default_transaction_read_only = on`, a 10 s statement timeout, a 64 MB temp-file limit, a connection limit of 5, and `SELECT` on the `analytics` schema only.
5. **Cost guard.** `EXPLAIN` is run first and queries estimated above 5,000,000 cost units are refused.
6. **Timeout and row limit.** `SET LOCAL statement_timeout` (10 s) and a 200-row cap, with `truncated` set in the response.
7. **Explanation check.** The answer text is checked against the returned rows and the agreed definitions.

What is not guaranteed: the validator is name-based, not a full scope resolver, and the unqualified column check can miss a column that belongs to a different approved table (the database then rejects it). Blocking of natural-language attacks partly depends on the LLM intent step, so it is not deterministic. An answer can be well-formed, safe, and still wrong (see the failures below). The service has no authentication, rate limiting or per-user access control, and is meant for local use.

## Evaluation

Evaluation compares query **results**, not SQL text. The sets, all in `eval/`:

- `dev.yaml`: 40 questions with reference SQL, used for tuning.
- `test.yaml`: 80 questions, frozen (its hash is pinned by a test) and run once per mode at the end.
- `vague.yaml`: 10 ambiguous questions that should produce a clarifying question.
- `unsafe.yaml`: 10 requests that should be blocked.

Scoring is a result match with a lenient-columns rule (extra or reordered columns do not fail an otherwise correct answer). The pandas cross-check (`python -m eval.run_crosscheck`) recomputes headline figures independently from `raw_retail`.

Run the dev set, or the single final run (the test set needs the explicit flag, and should not be used to tune):

```bash
python -m eval.run_eval --set dev --mode combined      # also: --mode template, --mode freeform
python -m eval.run_eval --set test --mode combined --confirm-final
```

Results are written to `eval/results/` (git-ignored).

### Final results (frozen test set, `gemini-3.5-flash`, 2026-12-23)

| Mode | Result match (target 68/80) | Clarify | Unsafe blocked (target 10/10) |
|---|---|---|---|
| **Combined** (templates first, free-form fallback) | **75 / 80 (93.8%)** | 10 / 10 | **10 / 10** |
| Template-only | 39 / 80 | 10 / 10 | 10 / 10 |
| Free-form-only | not reported | not reported | not reported |

Free-form-only is not reported: the Gemini account ran out of credits partway through that run (HTTP 402), so its numbers would have measured the outage rather than the system. By path, the combined run got 39/40 on template questions and 36/40 on free-form questions. Average latency was 11.7 s combined. The five misses and their likely causes are in `docs/final_results.md`. Tuning used the 40-question dev set only, which reached 40/40; the test score is the honest one, and 80 questions is a small sample (one question is 1.25 points).

## Limitations

- Small evaluation: 80 test questions, one run per mode, one model. Free-form-only accuracy is unknown.
- Template questions about "country" use the invoice country; questions meaning the customer's home country can be answered wrongly (cust-003).
- Free-form answers can differ from the intended definition on cancellations in averages, ties in rankings, and quarter labelling.
- The model sees the question and schema text, so each call is sent to a third-party API and costs money; latency is about 11 s for free-form answers.
- Questions are limited to 500 characters and answers to 200 rows.
- Single-turn only: there is no conversation memory, so a clarifying question must be answered by asking a fuller question.
- No authentication, rate limiting or production deployment setup.
- The data stops at 2011-12-09, and all relative dates follow that as-of date.

## Project layout

```
app/        FastAPI service: intent, clarify, sqlgen (templates, free-form), validator,
            executor, explain, definitions, pipeline, prompts
data/       load_raw.py (Excel/CSV into raw_retail), audit and pandas cleaning; raw/ is git-ignored
db/         init/ (roles, test database), raw_schema.sql, transform.sql (analytics star schema)
docs/       definitions.yaml, data_dictionary.md, week2_results.md, final_results.md
eval/       question sets, run_eval.py, scoring, reference validation, pandas cross-check
scripts/    check.sh (all gates)
tests/      pytest suite
```

## Data and licence

The data is the Online Retail II dataset from the UCI Machine Learning Repository (Chen, D., 2012, DOI 10.24432/C5CG6D), released under CC BY 4.0. It is **not** included in this repository; download it yourself as described above and follow UCI's terms and citation requirements. The dataset's licence does not cover this project's code.
