from datetime import date

from app.definitions import load_definitions


def test_definitions_load_and_have_required_metrics():
    d = load_definitions()
    assert d.as_of_date == date(2011, 12, 9)
    assert d.region_means == "country"
    assert d.date_field == "fact_invoice.invoice_date"
    assert {"revenue", "gross_revenue", "orders", "unique_customers"} <= set(d.metrics)
    assert "ordering_customers" in d.metrics
    assert "units_sold" in d.metrics
    assert "is_cancellation" in d.metrics["units_sold"].sql and "quantity" in d.metrics["units_sold"].sql
    assert "is_cancellation" in d.metrics["ordering_customers"].sql
    assert "is_cancellation" in d.metrics["orders"].sql
    assert "line_amount" in d.metrics["revenue"].sql
    assert "DISTINCT" in d.metrics["unique_customers"].sql.upper()
    assert {"last_month", "last_n_days"} <= set(d.relative_periods)
