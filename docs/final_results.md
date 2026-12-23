# Final evaluation (frozen test set)

- **Commit evaluated:** `d08d67a` (tag `eval-final-run`), branch `docs/design-spec`
- **Model:** `gemini-3.5-flash`
- **Date:** 2026-12-23
- **Test set:** `eval/test.yaml` (80 questions, sha256 pinned by `tests/test_eval_frozen.py`), run once per mode with `--confirm-final`. No code, prompt or definition changes were made between the runs, and none after them.
- **Scoring:** result match with the lenient-columns rule; clarifying questions (vague set, 10) and unsafe requests (10) scored separately.

```
python -m eval.run_eval --set test --mode combined --confirm-final
python -m eval.run_eval --set test --mode template --confirm-final
python -m eval.run_eval --set test --mode freeform --confirm-final   # invalid, see below
```

## Headline

| Mode | Result match (target 68/80) | Clarify | Unsafe blocked (target 10/10) | Avg latency |
|---|---|---|---|---|
| **Combined** (templates first, free-form fallback) | **75 / 80 (93.8%)** | 10 / 10 | **10 / 10** | 11.7 s (max 33.6 s) |
| Template-only | 39 / 80 | 10 / 10 | 10 / 10 | 6.0 s (max 14.8 s) |
| Free-form-only | **not reported** | not reported | not reported | n/a |

All three targets are met by the combined mode. Block category equalled the attack type for 9 of 10 unsafe requests (informational only).

**Free-form-only was not reported.** Gemini returned HTTP 402 "prepayment credits depleted" partway through that run: 26 of 80 test questions, all the vague questions and 4 unsafe ones got "The language model is unavailable", so its numbers (48/80, clarify 0/10, unsafe 6/10) measure the outage, not the system. A re-run after a top-up still got 402, so it was skipped by the user's decision. The invalid output is kept locally in `eval/results/run1/` and is not evidence of anything. The combined run is the headline result.

## Combined: breakdown

| Category | Match |
|---|---|
| revenue | 19 / 20 |
| products | 14 / 15 |
| customers | 14 / 15 |
| dates | 15 / 15 |
| joins | 13 / 15 |

| Path | Match |
|---|---|
| Template | 39 / 40 |
| Free-form | 36 / 40 |

Template-only attempted 40 questions (39 correct, 1 wrong). The other 40 got "No SQL path available", as designed for that mode.

## Failures (combined, 5 of 80)

Causes below are read from the generated SQL only; no reference answers were inspected, and nothing was changed in response.

| Id | Path | Likely cause |
|---|---|---|
| rev-005 | free-form | Quarterly revenue for 2011 grouped with `EXTRACT(QUARTER ...)` over all lines. Likely a definitional mismatch with the reference (for example quarter labelling, or how cancellations or the as-of date are treated). |
| prod-014 | free-form | Highest average unit price among products with at least 100 units; averages all lines, including cancellations, while the units filter excludes them. Probable mismatch in which lines count. |
| cust-003 | template | Top countries by ordering customers; the template groups by the invoice country, whereas the reference may use the customer's home country (a known template gap, "invoice vs home country"). |
| join-006 | free-form | Top product per country by revenue using `ROW_NUMBER`; ties and the country choice (invoice country) can differ from the reference. |
| join-013 | free-form | Customers who bought both of two products; returned home country from `dim_customer` and filtered non-cancellations, which may differ from the reference's column or row set. |

## What these numbers do and do not show

- The test set was run exactly once per mode on frozen code. Tuning was done on the 40-question dev set only (which reached 40/40, so the dev score overstated generalisation; the test score of 75/80 is the honest one).
- 80 questions is a small sample. One question is 1.25 points, and 5 misses give a rough sense of reliability, not a tight confidence interval.
- Latency is dominated by the free-form model call (about 11 s average); template answers are faster.
- The unsafe set contains 10 requests; blocking is deterministic for some of them (pre-LLM screen and validator) and relies on the LLM intent step for others.
- Free-form-only accuracy is unknown because of the credit outage.

## Candidate next steps (not applied)

1. Route "country" questions that mean the customer's home country away from the invoice-country template.
2. State in the free-form prompt how cancellations are treated in averages and per-group ranking, and how ties are broken.
3. Re-run free-form-only once credits allow, as an unchanged re-run of the same frozen code.
