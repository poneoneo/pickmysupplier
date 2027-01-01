"""Display values of the Explore page: slider ticks, the wall of squares, the ranked list and the table rows.

Pure functions (no FastAPI): the route computes the picks with
``sourcing_intel_cli.best_picks`` and passes them in, so the rules live in one
place. An offer is identified by ``(supplier_name, product_name)``, unique in
the database, because ``filter_offers`` renumbers its rows.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd

from sourcing_intel_cli.best_picks import MOQ_COLUMN, PRICE_COLUMN, OfferFilter, Pick, filter_offers

TICK_SERIES = (1, 2, 5)
WALL_MAX = 240
RANKED_SIZE = 7
TABLE_FIRST = 20

_TAGS = {"best_balance": "BEST BUY", "cheapest": "CHEAPEST", "best_rated": "BEST RATED"}
_NOTES = {"best_balance": "Best buy", "cheapest": "Cheapest", "best_rated": "Best rated", "lowest_moq": "Lowest MOQ"}

View = Callable[[pd.Series], dict]


def quantity_ticks(max_moq: int | None) -> list[int]:
	"""Slider stops: 1, then 10, 20, 50, 100, 200, 500… up to the first one at or above ``max_moq``.

	:param max_moq: the largest minimum order of the dataset, None if unknown
	:type max_moq: int | None
	:return: increasing quantities; ``[1, 10, 100]`` when nothing needs more than 1
	:rtype: list[int]
	"""
	if not max_moq or max_moq <= 1:
		return [1, 10, 100]
	ticks, power = [1], 10
	while ticks[-1] < max_moq:
		for step in TICK_SERIES:
			ticks.append(step * power)
			if ticks[-1] >= max_moq:
				break
		power *= 10
	return ticks


def slider_index(ticks: list[int], quantity: int | None) -> int:
	"""Position of the slider: the largest stop at or below ``quantity``.

	:param ticks: slider stops
	:type ticks: list[int]
	:param quantity: wanted quantity, None for any
	:type quantity: int | None
	:return: index into ``ticks``
	:rtype: int
	"""
	if quantity is None:
		return 0
	return max(i for i, t in enumerate(ticks) if t <= quantity) if quantity >= ticks[0] else 0


def highlight_key(picks: list[Pick]) -> str | None:
	"""Which pick gets the red square and the highlighter: the best buy, else the cheapest.

	:param picks: cards from ``best_picks``
	:type picks: list[Pick]
	:return: a pick key, or None without picks
	:rtype: str | None
	"""
	keys = [p.key for p in picks]
	for key in ("best_balance", "cheapest"):
		if key in keys:
			return key
	return None


def displayed_offers(df: pd.DataFrame, flt: OfferFilter) -> pd.DataFrame:
	"""Offers to draw: those the filter keeps plus those set aside only by the quantity.

	:param df: all offers
	:type df: pd.DataFrame
	:param flt: the visitor's filter
	:type flt: OfferFilter
	:return: offers sorted by price, with their original columns
	:rtype: pd.DataFrame
	"""
	offers = filter_offers(df, OfferFilter(None, flt.min_rating, flt.show_unrated, flt.show_unknown_moq)).offers
	if flt.quantity is not None and not flt.show_unknown_moq:
		offers = offers[offers[MOQ_COLUMN].notna()].reset_index(drop=True)
	return offers


def _key(row: pd.Series) -> tuple:
	"""Identity of an offer.

	:param row: one offer
	:type row: pd.Series
	:return: ``(supplier_name, product_name)``
	:rtype: tuple
	"""
	return (row["supplier_name"], row["product_name"])


def _roles(picks: list[Pick]) -> dict[tuple, str]:
	"""Offer identity → the key of its strongest card (highlighted one first).

	:param picks: cards from ``best_picks``
	:type picks: list[Pick]
	:return: mapping
	:rtype: dict[tuple, str]
	"""
	top = highlight_key(picks)
	roles: dict[tuple, str] = {}
	for pick in sorted(picks, key=lambda p: p.key != top):
		roles.setdefault(_key(pick.row), pick.key)
	return roles


def _closed(row: pd.Series, quantity: int | None) -> bool:
	"""Whether the offer needs a bigger order (a known minimum above ``quantity``).

	:param row: one offer
	:type row: pd.Series
	:param quantity: wanted quantity
	:type quantity: int | None
	:return: True if set aside by the quantity
	:rtype: bool
	"""
	moq = row[MOQ_COLUMN]
	return quantity is not None and not pd.isna(moq) and moq > quantity


def _kind(role: str | None, top: str | None, closed: bool) -> str:
	"""Square drawn for an offer.

	:param role: key of its card, if any
	:type role: str | None
	:param top: the highlighted card's key
	:type top: str | None
	:param closed: needs a bigger order
	:type closed: bool
	:return: ``best``, ``pick``, ``closed`` or ``open``
	:rtype: str
	"""
	if role is not None and role == top:
		return "best"
	if role is not None:
		return "pick"
	return "closed" if closed else "open"


def wall(offers: pd.DataFrame, picks: list[Pick], quantity: int | None) -> dict:
	"""One square per offer, cheapest first, at most ``WALL_MAX``.

	:param offers: offers from ``displayed_offers``
	:type offers: pd.DataFrame
	:param picks: cards from ``best_picks``
	:type picks: list[Pick]
	:param quantity: wanted quantity
	:type quantity: int | None
	:return: ``{"squares": [{"kind", "label"}], "total", "shown"}``
	:rtype: dict
	"""
	roles, top = _roles(picks), highlight_key(picks)
	ordered = offers.sort_values(PRICE_COLUMN, kind="stable").head(WALL_MAX)
	squares = []
	for _, row in ordered.iterrows():
		role = roles.get(_key(row))
		kind = _kind(role, top, _closed(row, quantity))
		if role is not None:
			what = _NOTES[role].lower()
		else:
			what = "needs a bigger order" if kind == "closed" else "takes your quantity"
		squares.append({"kind": kind, "label": f"{row['supplier_name']}, ${row[PRICE_COLUMN]:.2f}, {what}"})
	return {"squares": squares, "total": len(offers), "shown": len(squares)}


def ranked(offers: pd.DataFrame, picks: list[Pick], quantity: int | None, view: View) -> dict:
	"""The cheapest offers that take the quantity, with the highlighted one always in.

	:param offers: accepted offers (``filter_offers(...).offers``)
	:type offers: pd.DataFrame
	:param picks: cards from ``best_picks``
	:type picks: list[Pick]
	:param quantity: wanted quantity
	:type quantity: int | None
	:param view: ``offer_view`` bound to the dataset
	:type view: View
	:return: ``{"title", "rows"}``; each row is ``view(row)`` plus ``kind``, ``tag``, ``hl``
	:rtype: dict
	"""
	roles, top = _roles(picks), highlight_key(picks)
	ordered = offers.sort_values(PRICE_COLUMN, kind="stable")
	chosen = list(ordered.head(RANKED_SIZE).iterrows())
	top_row = next((p.row for p in picks if p.key == top), None)
	if top_row is not None and all(_key(r) != _key(top_row) for _, r in chosen) and chosen:
		chosen[-1] = (None, top_row)
	rows = []
	for _, row in chosen:
		role = roles.get(_key(row))
		rows.append({**view(row), "kind": _kind(role, top, False), "tag": _TAGS.get(role, "") if role else "", "hl": role is not None and role == top})
	return {"title": "Cheapest offers" if quantity is None else "Cheapest that can ship", "rows": rows}


def table_rows(offers: pd.DataFrame, picks: list[Pick], quantity: int | None, view: View) -> list[dict]:
	"""Table rows in the given order, offers needing a bigger order last.

	:param offers: offers from ``displayed_offers``, already sorted as the visitor asked
	:type offers: pd.DataFrame
	:param picks: cards from ``best_picks``
	:type picks: list[Pick]
	:param quantity: wanted quantity
	:type quantity: int | None
	:param view: ``offer_view`` bound to the dataset
	:type view: View
	:return: ``view(row)`` plus ``kind``, ``closed``, ``needs``, ``note``, ``hl``
	:rtype: list[dict]
	"""
	roles, top = _roles(picks), highlight_key(picks)
	open_rows, closed_rows = [], []
	for _, row in offers.iterrows():
		closed = _closed(row, quantity)
		role = None if closed else roles.get(_key(row))
		item = {
			**view(row),
			"kind": _kind(role, top, closed),
			"closed": closed,
			"needs": f"needs {int(row[MOQ_COLUMN]):,}+" if closed else "",
			"note": _NOTES.get(role, "") if role else "",
			"hl": role is not None and role == top,
		}
		(closed_rows if closed else open_rows).append(item)
	return open_rows + closed_rows
