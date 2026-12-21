from pathlib import Path

from app.config import ROOT
from data.clean_pandas import clean_frame
from data.load_raw import normalize_frame, read_source
from eval.crosscheck import CROSSCHECKS, check_crosscheck_coverage
from eval.pandas_helpers import first_purchase, home_country, product_names, round_half_up
from eval.schema import Question, load_questions

MINI = Path(__file__).parent / "fixtures" / "mini_retail.csv"


def _mini():
    return clean_frame(normalize_frame(read_source(MINI)))


def test_home_country_and_first_purchase_follow_the_earliest_invoice():
    df = _mini()
    home = home_country(df)
    assert home["12346"] == "United Kingdom"
    assert home["12347"] == "France"
    assert home["12348"] == "Germany"
    assert len(home) == 3  # the row without a customer id is ignored
    fp = first_purchase(df)
    assert str(fp["12346"]) == "2011-11-02"
    assert str(fp["12348"]) == "2011-10-15"  # earlier invoice number is not the earlier date


def test_product_names_and_rounding_helpers():
    names = product_names(_mini())
    assert names["71053"] == "WHITE METAL LANTERN"
    assert round_half_up(677.185, 2) == 677.19


def test_real_registry_covers_test_and_dev_sets():
    ev = Path(ROOT) / "eval"
    qs = load_questions(ev / "test.yaml", Question) + load_questions(ev / "dev.yaml", Question)
    assert check_crosscheck_coverage(qs) == []
    assert len(CROSSCHECKS) >= 30
