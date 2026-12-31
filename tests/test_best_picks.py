import pandas as pd
import pytest

from sourcing_intel_cli.best_picks import (
	OfferFilter,
	best_picks,
	coverage,
	filter_offers,
	parse_min_rating,
	parse_quantity,
)


def _offers() -> pd.DataFrame:
	nan = float("nan")
	return pd.DataFrame(
		{
			"short_name": ["a", "b", "c", "d", "e"],
			"supplier_name": ["s1", "s2", "s3", "s4", "s5"],
			"min_price": [5.80, 6.47, 15.99, 3.20, 4.00],
			"minimum_to_order": [100, 2, 1, nan, 1000],
			"review_score": [4.6, 4.9, nan, 4.5, 4.8],
			"review_count": [10, 121, 0, 10, 3],
		}
	)


def test_quantity_excludes_higher_moq_and_hides_unknown():
	r = filter_offers(_offers(), OfferFilter(quantity=200))
	assert list(r.offers["min_price"]) == [5.80, 6.47, 15.99]
	assert r.excluded_by_moq == 1 and r.hidden_unknown_moq == 1


def test_show_unknown_moq_keeps_it():
	r = filter_offers(_offers(), OfferFilter(quantity=200, show_unknown_moq=True))
	assert 3.20 in list(r.offers["min_price"]) and r.hidden_unknown_moq == 0


def test_min_rating_hides_unrated_and_counts_them():
	r = filter_offers(_offers(), OfferFilter(min_rating=4.6))
	assert list(r.offers["min_price"]) == [4.00, 5.80, 6.47]
	assert r.hidden_unrated == 1


def _both_unknown() -> pd.DataFrame:
	"""x: no MOQ nor rating; y: unrated, MOQ 50; z: unknown MOQ, rated 4.0; w: unrated, over the MOQ limit."""
	nan = float("nan")
	return pd.DataFrame(
		{
			"short_name": ["x", "y", "z", "w"],
			"supplier_name": ["s1", "s2", "s3", "s4"],
			"min_price": [1.0, 2.0, 3.0, 4.0],
			"minimum_to_order": [nan, 50, nan, 5000],
			"review_score": [nan, nan, 4.0, nan],
			"review_count": [0, 0, 5, 0],
		}
	)


def test_hidden_counts_are_what_each_toggle_would_reveal():
	"""An offer hidden by both criteria (or past the MOQ limit) is counted by neither toggle."""
	r = filter_offers(_both_unknown(), OfferFilter(quantity=200, min_rating=3.5))
	assert r.offers.empty
	assert r.hidden_unrated == 1  # y only: x stays hidden for its unknown MOQ, w is over the limit
	assert r.hidden_unknown_moq == 1  # z only: x stays hidden as unrated
	assert r.excluded_by_moq == 1


def test_hidden_counts_match_the_offers_a_toggle_reveals():
	df = _both_unknown()
	base = filter_offers(df, OfferFilter(quantity=200, min_rating=3.5))
	unrated_on = filter_offers(df, OfferFilter(quantity=200, min_rating=3.5, show_unrated=True))
	moq_on = filter_offers(df, OfferFilter(quantity=200, min_rating=3.5, show_unknown_moq=True))
	assert len(unrated_on.offers) - len(base.offers) == base.hidden_unrated
	assert len(moq_on.offers) - len(base.offers) == base.hidden_unknown_moq
	# With one toggle on, the other count includes the offer failing both.
	assert unrated_on.hidden_unknown_moq == 2 and moq_on.hidden_unrated == 2


def test_unknown_moq_below_min_rating_is_not_counted_as_hidden_unknown_moq():
	nan = float("nan")
	df = pd.DataFrame(
		{
			"short_name": ["x"], "supplier_name": ["s1"], "min_price": [1.0],
			"minimum_to_order": [nan], "review_score": [2.0], "review_count": [3],
		}
	)
	r = filter_offers(df, OfferFilter(quantity=200, min_rating=4.0))
	assert r.hidden_unknown_moq == 0 and r.hidden_unrated == 0


def test_no_filter_keeps_everything_sorted_by_price():
	r = filter_offers(_offers(), OfferFilter())
	assert list(r.offers["min_price"]) == [3.20, 4.00, 5.80, 6.47, 15.99]


def test_filter_does_not_mutate_input():
	df = _offers()
	before = df.copy()
	filter_offers(df, OfferFilter(quantity=200, min_rating=4.6))
	pd.testing.assert_frame_equal(df, before)


def test_picks_with_ratings():
	picks = {p.key: p for p in best_picks(filter_offers(_offers(), OfferFilter()).offers)}
	assert set(picks) == {"cheapest", "best_rated", "best_balance"}
	assert picks["cheapest"].row["min_price"] == 3.20
	assert picks["best_rated"].row["review_score"] == 4.9
	# notes 4.5/4.6/4.8/4.9 -> médiane 4.7 -> {4.8 à 4.00, 4.9 à 6.47} -> 4.00
	assert picks["best_balance"].label == "Best buy"
	assert picks["best_balance"].row["min_price"] == 4.00


def test_picks_without_any_rating():
	df = _offers().assign(review_score=float("nan"))
	keys = [p.key for p in best_picks(df)]
	assert keys == ["cheapest", "lowest_moq"]


def test_picks_without_rating_nor_moq():
	df = _offers().assign(review_score=float("nan"), minimum_to_order=float("nan"))
	assert [p.key for p in best_picks(df)] == ["cheapest"]


def test_picks_empty():
	assert best_picks(_offers().iloc[0:0]) == []


def test_best_rated_tie_breaks_on_review_count():
	df = _offers().assign(review_score=4.9)
	pick = next(p for p in best_picks(df) if p.key == "best_rated")
	assert pick.row["review_count"] == 121


def test_coverage():
	assert coverage(_offers()) == {"ratings": pytest.approx(0.8), "moq": pytest.approx(0.8)}


@pytest.mark.parametrize("raw", ["abc", "-5", "0", "1e12", "2.5"])
def test_parse_quantity_rejects(raw):
	assert parse_quantity(raw) == (None, "Enter a whole number of units, e.g. 200.")


def test_parse_quantity_accepts_and_blank():
	assert parse_quantity(" 200 ") == (200, None) and parse_quantity("") == (None, None)
	assert parse_quantity(None) == (None, None)


@pytest.mark.parametrize("raw,expected", [("4.5", (4.5, None)), ("", (None, None)), ("7", (None, "Enter a rating between 0 and 5."))])
def test_parse_min_rating(raw, expected):
	assert parse_min_rating(raw) == expected
