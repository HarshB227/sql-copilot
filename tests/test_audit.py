import pytest

from data.audit import render_markdown, run_audit, top_non_product_codes

pytestmark = pytest.mark.db


def test_audit_counts_on_mini_fixture(mini_raw):
    r = run_audit(mini_raw)
    assert r["total_rows"] == 11
    assert r["exact_duplicate_rows"] == 1
    assert r["null_customer_id"] == 1
    assert r["null_description"] == 0
    assert r["cancellation_rows"] == 1
    assert r["cancellation_positive_qty"] == 0
    assert r["noncancel_nonpositive_qty"] == 0
    assert r["nonpositive_price_rows"] == 1
    assert r["non_product_rows"] == 1
    assert r["distinct_invoices"] == 7
    assert r["distinct_customers"] == 3
    assert r["invoices_multi_customer"] == 0
    assert r["invoices_multi_country"] == 0
    assert r["invoices_multi_date"] == 0
    assert r["stock_codes_multi_description"] == 0
    assert str(r["min_invoice_date"]) == "2011-10-15 13:00:00"
    assert str(r["max_invoice_date"]) == "2011-12-04 08:15:00"


def test_top_non_product_codes_and_report(mini_raw):
    assert top_non_product_codes(mini_raw) == [("POST", 1)]
    report = render_markdown(run_audit(mini_raw), [("POST", 1)])
    assert "# Data audit report" in report
    assert "exact_duplicate_rows" in report
    assert "POST" in report
