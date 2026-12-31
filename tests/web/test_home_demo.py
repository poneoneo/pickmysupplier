"""Données de la démo de l'accueil : offres, états par seuil de quantité, économie."""

import json

import pytest

from web.home_demo import build_home_demo, demo_view, saving, state_at
from web.routes import pages


@pytest.fixture
def df(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	return pages._load_demo_df()


@pytest.fixture
def demo(df):
	return build_home_demo(df)


def test_eight_offers_cheapest_first(demo):
	assert [o["price"] for o in demo["offers"]] == [35.55, 72.01, 75.75, 111.38, 156.59, 161.45, 164.93, 199.22]
	assert demo["offers"][3] == {
		"id": 3, "supplier": "Supplier 04", "country": "Italy", "model": "Model 038", "price": 111.38, "moq": 20, "rating": 4.0,
	}


def test_states_follow_best_picks(demo):
	got = [(s["from"], s["cheapest"], s["best_rated"], s["best_buy"]) for s in demo["states"]]
	assert got == [(1, 0, 6, 5), (10, 0, 6, 5), (20, 0, 6, 3), (50, 0, 6, 0), (100, 0, 6, 1)]


@pytest.mark.parametrize("quantity, amount", [(1, 0), (10, 17), (20, 953), (50, 6052), (100, 6198)])
def test_savings_of_the_spec(demo, quantity, amount):
	assert round(saving(demo, quantity)) == amount


def test_state_between_two_thresholds(demo):
	assert state_at(demo, 49)["from"] == 20 and state_at(demo, 120)["from"] == 100


def test_demo_is_plain_json(demo):
	assert json.loads(json.dumps(demo, allow_nan=False)) == demo


@pytest.mark.parametrize("column", ["min_price", "minimum_to_order", "review_score"])
def test_incomplete_category_is_refused(df, column):
	with pytest.raises(ValueError):
		build_home_demo(df.assign(**{column: float("nan")}))


def test_empty_category_is_refused(df):
	with pytest.raises(ValueError):
		build_home_demo(df[df["product_name"].str.startswith("cotton")])


def test_view_at_twenty_units(demo):
	view = demo_view(demo, 20)
	assert [kind for _, kind in view["tiles"]] == ["pick", "closed", "closed", "best", "open", "open", "pick", "open"]
	assert [o["id"] for o, _ in view["rows"]] == [0, 3, 4, 5, 6, 7, 1, 2]
	assert view["open_count"] == 6 and view["next"] == {"from": 50, "count": 1}
	assert view["cheapest"]["id"] == 0 and view["best_rated"]["id"] == 6 and view["best_buy"]["id"] == 3


def test_view_when_everything_is_open(demo):
	assert demo_view(demo, 100)["next"] is None


def test_best_buy_wins_over_cheapest(demo):
	assert demo_view(demo, 50)["tiles"][0] == (0, "best")
