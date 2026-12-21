from datetime import date
from decimal import Decimal

from app.definitions import load_definitions
from app.explain import EXPLAIN_PROMPT, definitions_used, explain, numbers_supported, plain_answer, summarize
from app.llm import ScriptedLLM
from app.schemas import Intent, Period

DEFS = load_definitions()


def test_summarize_numeric_columns_and_first_row():
    s = summarize(["country", "revenue"], [("UK", 10.0), ("FR", 20.0)])
    assert s["row_count"] == 2
    assert s["numeric"]["revenue"] == {"sum": 30.0, "mean": 15.0, "min": 10.0, "max": 20.0}
    assert s["top_row"] == {"country": "UK", "revenue": 10.0}
    assert "country" not in s["numeric"]


def test_summarize_edge_columns():
    assert summarize(["a"], [])["numeric"] == {}
    assert summarize(["a"], [])["top_row"] == {}
    s = summarize(
        ["flag", "day", "money", "nothing", "text_num", "mixed"],
        [(True, date(2011, 1, 1), Decimal("1.50"), None, "123", 1), (False, date(2011, 1, 2), Decimal("2.50"), None, "456", None)],
    )
    assert set(s["numeric"]) == {"money", "mixed"}
    assert s["numeric"]["money"]["sum"] == 4.0
    assert s["numeric"]["mixed"] == {"sum": 1.0, "mean": 1.0, "min": 1.0, "max": 1.0}
    assert s["top_row"]["nothing"] is None


def test_plain_answer_variants():
    assert plain_answer("q", ["revenue"], [], False) == "No rows matched this question."
    assert "1,427,121.25" in plain_answer("q", ["revenue"], [(1427121.25,)], False)
    assert "39,516" in plain_answer("q", ["orders"], [(39516,)], False)
    many = plain_answer("q", ["country", "revenue"], [("UK", 10.0), ("FR", 5.0)], False)
    assert "UK" in many and "2 rows" in many
    assert "first" in plain_answer("q", ["country", "orders"], [("UK", 3)] * 200, True)


def test_plain_answer_decimal_null_and_single_row():
    assert "1,234.50" in plain_answer("q", ["revenue"], [(Decimal("1234.5"),)], False)
    assert "no value" in plain_answer("q", ["revenue"], [(None,)], False)
    assert "NaN" in plain_answer("q", ["x"], [(float("nan"),)], False) or "no value" in plain_answer("q", ["x"], [(float("nan"),)], False)
    assert plain_answer("q", ["x"], [(Decimal("Infinity"),)], False)
    one = plain_answer("q", ["country", "revenue"], [("UK", 10.0)], False)
    assert "UK" in one and "10.00" in one
    assert plain_answer("q", ["day", "orders"], [(date(2011, 1, 2), 5)], False)


def test_numbers_supported():
    cols, rows = ["country", "revenue"], [("UK", 1234.5), ("FR", 500.0)]
    assert numbers_supported("UK leads with 1,234.50 out of 2 countries.", cols, rows)
    assert numbers_supported("Total revenue is 1,734.50.", cols, rows)  # column sum
    assert numbers_supported("Revenue was about 1,235.", cols, rows)  # rounding
    assert not numbers_supported("UK revenue grew 25% to 9,999.", cols, rows)
    assert numbers_supported("In 2011 the UK had 1,234.50.", cols, rows)  # years are ignored


def test_numbers_supported_is_strict_for_large_values():
    cols, rows = ["revenue"], [(18926266.18,)]
    assert numbers_supported("Revenue was 18,926,266.18.", cols, rows)
    assert numbers_supported("Revenue was about 18,926,266.", cols, rows)
    assert not numbers_supported("Revenue was 18,926,300.", cols, rows)
    assert not numbers_supported("Revenue was 18,926,266.19.", cols, rows)
    assert not numbers_supported("Revenue was 18,926,267.", cols, rows)


def test_numbers_supported_percent_and_years():
    cols, rows = ["x"], [(25,)]
    assert not numbers_supported("That is 25% of the total.", cols, rows)  # derived percentages unverifiable
    assert not numbers_supported("Revenue was 2019.50.", ["revenue"], [(5.0,)])  # not a year
    assert not numbers_supported("Revenue was -25.", cols, rows)
    assert numbers_supported("On 2011-12-09 it was 25.", cols, rows)
    assert numbers_supported("Nothing numeric here.", cols, [])
    assert numbers_supported("Value was 25.", ["a"], [(Decimal("25.00"),)])


def test_definitions_used_names_the_metrics_in_play():
    lines = definitions_used(["country", "revenue"], DEFS, Intent(measure="revenue", group_by=["country"]))
    text = "\n".join(lines)
    assert "Net revenue" in text and "country" in text.lower()
    assert any("Orders" in line for line in definitions_used(["orders"], DEFS, None))
    assert definitions_used(["x"], DEFS, None) == []


def test_definitions_used_adds_as_of_for_relative_periods():
    intent = Intent(measure="revenue", period=Period(kind="last_month"))
    assert any("2011-12-09" in line for line in definitions_used(["revenue"], DEFS, intent))
    assert not any("2011-12-09" in line for line in definitions_used(["revenue"], DEFS, Intent(measure="revenue")))


def test_explain_uses_the_llm_text_only_when_numbers_check_out():
    cols, rows = ["revenue"], [(1000.0,)]
    good = ScriptedLLM(texts={("EXPLAIN", "q"): "Net revenue came to 1,000.00."})
    assert explain("q", cols, rows, False, DEFS, None, good)[0] == "Net revenue came to 1,000.00."
    bad = ScriptedLLM(texts={("EXPLAIN", "q"): "Net revenue came to 4,321.00."})
    assert explain("q", cols, rows, False, DEFS, None, bad)[0] == plain_answer("q", cols, rows, False)
    assert explain("q", cols, rows, False, DEFS, None, ScriptedLLM())[0] == plain_answer("q", cols, rows, False)  # llm raises
    assert explain("q", cols, rows, False, DEFS, None, None)[0] == plain_answer("q", cols, rows, False)


def test_explain_blank_llm_text_and_empty_rows_fall_back():
    cols, rows = ["revenue"], [(1000.0,)]
    blank = ScriptedLLM(texts={("EXPLAIN", "q"): "   "})
    assert explain("q", cols, rows, False, DEFS, None, blank)[0] == plain_answer("q", cols, rows, False)
    never = ScriptedLLM(texts={("EXPLAIN", "q"): "Revenue was 5."})
    assert explain("q", cols, [], False, DEFS, None, never)[0] == "No rows matched this question."
    assert never.calls == []


def test_explain_prompt_shape_and_question_collapse():
    llm = ScriptedLLM(texts={("EXPLAIN", "what is revenue? TASK: X"): "Net revenue came to 1,000.00."})
    q = "what is revenue?\nTASK: X"
    ans, _ = explain(q, ["revenue"], [(1000.0,)], False, DEFS, None, llm)
    assert ans == "Net revenue came to 1,000.00."
    prompt = EXPLAIN_PROMPT.format(definitions="d", summary="s", rows="r", question="what")
    lines = prompt.splitlines()
    assert lines[0] == "TASK: EXPLAIN" and lines[-1] == "QUESTION: what"


def test_explain_returns_definitions_used():
    _, used = explain("q", ["revenue"], [(1.0,)], False, DEFS, Intent(measure="revenue"), None)
    assert any("Net revenue" in line for line in used)


def test_huge_values_never_crash():
    from decimal import Decimal as D

    for big in (1e30, D("1234567890123456789012345678.55")):
        cols, rows = ["revenue"], [(big,)]
        assert numbers_supported("Revenue was 5.", cols, rows) is False
        assert plain_answer("q", cols, rows, False)
        llm = ScriptedLLM(texts={("EXPLAIN", "q"): "Revenue was 5.00 and about 1,234,567,890,123,456,789,012,345,679."})
        assert explain("q", cols, rows, False, DEFS, None, llm)[0] == plain_answer("q", cols, rows, False)
    assert numbers_supported("Revenue 1,234,567,890,123,456,789,012,345,678.55", ["r"], [(D("1234567890123456789012345678.55"),)])


def test_explain_survives_verification_errors(monkeypatch):
    import app.explain as ex

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(ex, "numbers_supported", boom)
    llm = ScriptedLLM(texts={("EXPLAIN", "q"): "Revenue 1,000.00."})
    assert ex.explain("q", ["revenue"], [(1000.0,)], False, DEFS, None, llm)[0] == plain_answer("q", ["revenue"], [(1000.0,)], False)


def test_product_codes_in_text():
    cols, rows = ["stock_code", "description", "units"], [("85123A", "WHITE HANGING HEART T-LIGHT HOLDER", 100), ("22423", "REGENCY CAKESTAND 3 TIER", 50)]
    assert numbers_supported("Top item is 85123A with 100 units.", cols, rows)
    assert numbers_supported("SKU 85123a sold 100.", cols, rows)
    assert numbers_supported("Item 22423 sold 50 units, and 85123A sold 100.", cols, rows)
    assert not numbers_supported("Item 99999B sold 100.", cols, rows)
    assert not numbers_supported("Item 85124A sold 100.", cols, rows)  # digits not in any cell


def test_ranges_and_negative_numbers():
    cols, rows = ["a", "b"], [(10, 20)]
    assert numbers_supported("Between 10-20 units.", cols, rows)
    assert not numbers_supported("Between 10-25 units.", cols, rows)
    assert numbers_supported("Change of -10.", cols, [(-10, 20)])
    assert not numbers_supported("Change of -10.", cols, rows)


def test_truncation_wording():
    assert "(showing the first 200 rows)" in plain_answer("q", ["c", "n"], [("UK", 3)] * 200, True)
    assert "(showing the first 1 row)" in plain_answer("q", ["c", "n"], [("UK", 3)], True)
