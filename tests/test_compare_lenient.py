from datetime import date
from decimal import Decimal

import pandas as pd

from eval.compare import results_match, results_match_lenient


def test_extra_columns_and_reordered_columns_are_accepted():
    ref = [("UK", 10.0), ("FR", 5.0)]
    assert results_match_lenient(ref, [(10.0, "UK", "x"), (5.0, "FR", "y")])
    assert results_match_lenient(ref, [("UK", 10.0, 1), ("FR", 5.0, 2)])
    assert not results_match(ref, [("UK", 10.0, 1), ("FR", 5.0, 2)])  # strict still strict


def test_missing_reference_column_fails():
    assert not results_match_lenient([("UK", 10.0)], [("UK",)])


def test_row_count_must_match_and_values_must_match():
    ref = [("UK", 10.0), ("FR", 5.0)]
    assert not results_match_lenient(ref, [("UK", 10.0)])
    assert not results_match_lenient(ref, [("UK", 10.0), ("FR", 6.0)])
    assert not results_match_lenient(ref, [("UK", 10.0), ("DE", 5.0)])


def test_row_alignment_is_verified_not_just_column_multisets():
    ref = [("UK", 10.0), ("FR", 5.0)]
    swapped = [("UK", 5.0), ("FR", 10.0)]  # same values per column, wrong pairing
    assert not results_match_lenient(ref, swapped)


def test_numeric_tolerance_cents_for_large_values_and_tight_for_fractions():
    assert results_match_lenient([(1427121.25,)], [(1427121.249,)])
    assert results_match_lenient([(18926266.18,)], [(18926266.2,)])  # relative tolerance
    assert not results_match_lenient([(0.8412,)], [(0.8449,)])  # 4-decimal fractions stay tight
    assert results_match_lenient([(0.8412,)], [(0.84121,)])
    assert not results_match_lenient([(12.0,)], [(12.5,)])


def test_decimals_ints_numpy_and_nan_are_normalised():
    import numpy as np

    assert results_match_lenient([(Decimal("5.00"), 3)], [(np.float64(5.0), np.int64(3))])
    assert results_match_lenient([(None,)], [(float("nan"),)])


def test_dates_and_timestamps_match_as_dates():
    assert results_match_lenient([(date(2011, 11, 1), 1.0)], [(pd.Timestamp("2011-11-01"), 1.0)])
    assert not results_match_lenient([(date(2011, 11, 1),)], [(pd.Timestamp("2011-11-02"),)])


def test_order_matters_only_when_asked():
    ref = [("A", 3.0), ("B", 2.0), ("C", 1.0)]
    shuffled = [("C", 1.0), ("A", 3.0), ("B", 2.0)]
    assert results_match_lenient(ref, shuffled)
    assert not results_match_lenient(ref, shuffled, order_matters=True)
    assert results_match_lenient(ref, ref, order_matters=True)


def test_empty_results_match_each_other_only():
    assert results_match_lenient([], [])
    assert not results_match_lenient([], [(1,)])


def test_duplicate_valued_columns_can_each_find_a_distinct_column():
    ref = [(1.0, 1.0), (2.0, 2.0)]
    assert results_match_lenient(ref, [(1.0, 1.0), (2.0, 2.0)])
    assert not results_match_lenient(ref, [(1.0,), (2.0,)])


# --- hardening beyond the brief ---


def test_near_ties_across_rounding_boundary_still_pair_up():
    # 1.004999 and 1.005001 round to different 2dp sort keys; rows must still pair by closeness.
    ref = [(1.0049999, "x"), (1.0050001, "y")]
    got = [(1.0050001, "x"), (1.0049999, "y")]  # within tolerance of ref, pairing is fine
    assert results_match_lenient(ref, got)


def test_unordered_rows_differing_only_within_tolerance_match():
    ref = [(2.004, "p"), (2.006, "q"), (9.0, "r")]
    got = [(9.0, "r"), (2.006, "q"), (2.004, "p")]
    assert results_match_lenient(ref, got)


def test_integers_compare_exactly_not_by_tolerance():
    assert not results_match_lenient([(5000000,)], [(5000003,)])
    assert not results_match_lenient([(12345678901,)], [(12345678902,)])
    assert results_match_lenient([(3,)], [(3.0,)])


def test_booleans_do_not_equal_numbers():
    assert results_match_lenient([(True,)], [(True,)])
    assert not results_match_lenient([(True,)], [(1,)])
    assert not results_match_lenient([(1.0,)], [(True,)])
    assert not results_match_lenient([(False,)], [(0,)])


def test_none_is_not_zero_or_empty_string():
    assert not results_match_lenient([(None,)], [(0,)])
    assert not results_match_lenient([(None,)], [("",)])
    assert results_match_lenient([(None, 1.0), ("a", 2.0)], [("a", 2.0, 0), (None, 1.0, 0)])


def test_infinities_match_themselves():
    inf = float("inf")
    assert results_match_lenient([(inf,)], [(inf,)])
    assert not results_match_lenient([(inf,)], [(-inf,)])


def test_many_identical_columns_do_not_blow_up_or_false_fail():
    ref = [(1.0,) * 8, (2.0,) * 8]
    got = [(1.0,) * 12, (2.0,) * 12]
    assert results_match_lenient(ref, got)


def test_correct_assignment_found_among_many_ambiguous_candidates():
    # first 9 columns identical decoys, the real second reference column is the last one
    ref = [(1.0, 10.0), (1.0, 20.0), (1.0, 30.0)]
    got = [(1.0,) * 9 + (10.0,), (1.0,) * 9 + (20.0,), (1.0,) * 9 + (30.0,)]
    assert results_match_lenient(ref, got)
