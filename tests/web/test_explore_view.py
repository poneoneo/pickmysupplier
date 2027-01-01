"""Display values of the Explore page: slider ticks, squares, ranked list, table rows."""

import pandas as pd

from sourcing_intel_cli.best_picks import OfferFilter, best_picks, filter_offers
from web import explore_view as ev


def _offers(rows: list[tuple]) -> pd.DataFrame:
	"""Offers from (supplier, price, moq, rating) tuples; rating/moq may be None."""
	return pd.DataFrame(
		[
			{
				"supplier_name": s,
				"product_name": f"item {i}",
				"short_name": None,
				"min_price": p,
				"max_price": p + 1,
				"minimum_to_order": m,
				"review_score": r,
				"review_count": 10 * i,
				"country_name": "chine",
				"years_as_gold_supplier": 3,
				"verification_mode": "unknown",
			}
			for i, (s, p, m, r) in enumerate(rows)
		]
	)


def _view(row: pd.Series) -> dict:
	return {"supplier": row["supplier_name"], "price": f"${row['min_price']:.2f}"}


def _setup(df: pd.DataFrame, quantity: int | None):
	flt = OfferFilter(quantity=quantity)
	result = filter_offers(df, flt)
	picks = best_picks(result.offers)
	return ev.displayed_offers(df, flt), result, picks


def test_ticks_follow_1_2_5_up_to_the_largest_moq():
	assert ev.quantity_ticks(100) == [1, 10, 20, 50, 100]
	assert ev.quantity_ticks(2000)[-1] == 2000
	assert ev.quantity_ticks(120)[-1] == 200
	assert ev.quantity_ticks(None) == [1, 10, 100]
	assert ev.quantity_ticks(1) == [1, 10, 100]


def test_slider_index():
	assert ev.slider_index([1, 10, 20, 50], 35) == 2
	assert ev.slider_index([1, 10, 20, 50], None) == 0
	assert ev.slider_index([1, 10, 20, 50], 5000) == 3


def test_highlight_is_best_buy_else_cheapest():
	rated = _offers([("a", 5, 1, 3.0), ("b", 6, 1, 4.5), ("c", 9, 1, 4.9)])
	assert ev.highlight_key(best_picks(rated)) == "best_balance"
	unrated = _offers([("a", 5, 1, None), ("b", 6, 1, None)])
	assert ev.highlight_key(best_picks(unrated)) == "cheapest"
	assert ev.highlight_key([]) is None


def test_displayed_offers_keep_closed_but_hide_unknown_moq_like_the_filter():
	df = _offers([("a", 5, 100, 4.0), ("b", 6, None, 4.0), ("c", 7, 1, 4.0)])
	shown = ev.displayed_offers(df, OfferFilter(quantity=10))
	assert list(shown["supplier_name"]) == ["a", "c"]
	shown = ev.displayed_offers(df, OfferFilter(quantity=10, show_unknown_moq=True))
	assert list(shown["supplier_name"]) == ["a", "b", "c"]


def test_wall_kinds_and_order():
	df = _offers([("c", 9, 1, 4.9), ("a", 5, 100, 4.6), ("b", 6, None, 4.5), ("d", 7, 1, 3.0)])
	shown, _, picks = _setup(df, None)
	wall = ev.wall(shown, picks, None)
	assert [s["kind"] for s in wall["squares"]].count("best") == 1
	assert "closed" not in [s["kind"] for s in wall["squares"]]
	df2 = _offers([("c", 9, 1, 4.9), ("a", 5, 100, 4.6), ("d", 7, 1, 3.0)])
	shown, _, picks = _setup(df2, 10)
	squares = ev.wall(shown, picks, 10)["squares"]
	assert squares[0]["kind"] == "closed" and "a" in squares[0]["label"]
	assert [s["kind"] for s in squares].count("best") == 1


def test_unknown_moq_is_never_closed():
	df = _offers([("a", 5, None, 4.0), ("b", 6, 1, 4.0)])
	shown, _, picks = _setup(df, None)
	kinds = {s["label"].split(",")[0]: s["kind"] for s in ev.wall(shown, picks, 3)["squares"]}
	assert kinds["a"] != "closed"


def test_wall_is_capped_at_240():
	df = _offers([(f"s{i}", float(i + 1), 1, 4.0) for i in range(300)])
	shown, _, picks = _setup(df, None)
	wall = ev.wall(shown, picks, None)
	assert (wall["shown"], wall["total"], len(wall["squares"])) == (240, 300, 240)


def test_ranked_always_contains_the_highlight():
	rows = [(f"cheap{i}", float(i + 1), 1, 1.0) for i in range(8)]
	rows += [("best", 50.0, 1, 4.7)] + [(f"good{i}", 60.0 + i, 1, 4.6) for i in range(9)]
	df = _offers(rows)
	shown, result, picks = _setup(df, 10)
	ranked = ev.ranked(result.offers, picks, 10, _view)
	assert len(ranked["rows"]) == 7
	last = ranked["rows"][-1]
	assert last["supplier"] == "best" and last["tag"] == "BEST BUY" and last["hl"] is True
	assert sum(r["hl"] for r in ranked["rows"]) == 1


def test_ranked_title():
	df = _offers([("a", 5, 1, 4.0), ("b", 6, 1, 4.5)])
	shown, result, picks = _setup(df, 10)
	assert ev.ranked(result.offers, picks, 10, _view)["title"] == "Cheapest that can ship"
	shown, result, picks = _setup(df, None)
	assert ev.ranked(result.offers, picks, None, _view)["title"] == "Cheapest offers"


def test_table_closed_rows_go_last_keeping_order():
	df = _offers([("a", 9, 100, 4.0), ("b", 8, 1, 4.1), ("c", 7, 200, 4.2), ("d", 6, 1, 4.3)])
	shown, result, picks = _setup(df, 10)
	ordered = shown.sort_values("min_price", ascending=False, kind="stable")
	rows = ev.table_rows(ordered, picks, 10, _view)
	assert [r["supplier"] for r in rows] == ["b", "d", "a", "c"]
	assert [r["closed"] for r in rows] == [False, False, True, True]
	assert rows[2]["needs"] == "needs 100+" and rows[3]["needs"] == "needs 200+"
	assert sum(r["hl"] for r in rows) == 1


def test_quantity_below_every_minimum():
	df = _offers([("a", 5, 5, 4.0), ("b", 6, 10, 4.5), ("c", 7, None, 4.2)])
	flt = OfferFilter(quantity=3, show_unknown_moq=True)
	result = filter_offers(df, flt)
	picks = best_picks(result.offers)
	shown = ev.displayed_offers(df, flt)
	kinds = {s["label"].split(",")[0]: s["kind"] for s in ev.wall(shown, picks, 3)["squares"]}
	assert kinds["a"] == "closed" and kinds["b"] == "closed" and kinds["c"] != "closed"
	assert [r["supplier"] for r in ev.ranked(result.offers, picks, 3, _view)["rows"]] == ["c"]
	assert ev.ranked(_offers([("a", 1.0, 1, 4.0)]).iloc[0:0], [], 3, _view)["rows"] == []
