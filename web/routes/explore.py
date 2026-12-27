"""Explore page: pick a dataset, filter by quantity and rating, compare offers."""

import re
from urllib.parse import urlencode

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from sourcing_intel_cli.best_picks import (
	OfferFilter,
	best_picks,
	coverage,
	filter_offers,
	parse_min_rating,
	parse_quantity,
)
from sourcing_intel_cli.data_coverage import mark_missing_values, unavailable_columns
from sourcing_intel_cli.explore_data import load_products_with_suppliers
from sourcing_intel_cli.ingest import DEMO_DB, ensure_demo_db
from web.datasets_web import EXAMPLE_KEY, list_datasets
from web.rendering import render
from web.sessions import session_id

router = APIRouter()

# Sortable table columns: query value -> DataFrame column.
SORT_COLUMNS = {
	"supplier": "supplier_name",
	"product": "short_name",
	"price": "min_price",
	"moq": "minimum_to_order",
	"rating": "review_score",
	"country": "country_name",
	"years": "years_as_gold_supplier",
}
# Column headers, in table order: (sort key, label).
COLUMNS = [
	("supplier", "Supplier"),
	("product", "Product"),
	("price", "Price"),
	("moq", "MOQ"),
	("rating", "Rating"),
	("country", "Country"),
	("years", "Years"),
]


def format_price(low: object, high: object) -> str:
	"""Price range as ``$5.80–7.20`` (``$5.80`` when both ends match).

	:param low: minimum price
	:type low: object
	:param high: maximum price
	:type high: object
	:return: display text
	:rtype: str
	"""
	low_f, high_f = float(low), float(high)
	if pd.isna(high_f) or high_f <= low_f:
		return f"${low_f:,.2f}"
	return f"${low_f:,.2f}–{high_f:,.2f}"


def format_rating(score: object, count: object) -> str:
	"""Rating as ``4.6 (10)``, or ``— · No reviews yet`` when unrated.

	:param score: review score (NaN if unrated)
	:type score: object
	:param count: number of reviews
	:type count: object
	:return: display text
	:rtype: str
	"""
	if pd.isna(score):
		return "— · No reviews yet"
	reviews = 0 if pd.isna(count) else int(count)
	return f"{float(score):.1f} ({reviews})"


def _offer_view(row: pd.Series, show_verified: bool) -> dict:
	"""Turn one offer into display-ready values.

	:param row: one offer
	:type row: pd.Series
	:param show_verified: whether the verified column exists
	:type show_verified: bool
	:return: strings for the templates
	:rtype: dict
	"""
	moq = row["minimum_to_order"]
	name = row.get("short_name")
	if not isinstance(name, str) or not name.strip():
		name = row["product_name"]
	verified = ""
	if show_verified:
		verified = "Verified" if str(row.get("verification_mode") or "").lower() == "verified" else "Not verified"
	years = row.get("years_as_gold_supplier")
	return {
		"supplier": row["supplier_name"],
		"product": name,
		"price": format_price(row["min_price"], row["max_price"]),
		"moq": "MOQ unknown" if pd.isna(moq) else f"{int(moq):,}",
		"rating": format_rating(row["review_score"], row["review_count"]),
		"country": row["country_name"] if isinstance(row["country_name"], str) else "",
		"years": "" if pd.isna(years) else int(years),
		"verified": verified,
	}


def _sorted(offers: pd.DataFrame, sort: str, direction: str) -> pd.DataFrame:
	"""Sort offers by a whitelisted column; missing values always last.

	:param offers: filtered offers (already price-sorted)
	:type offers: pd.DataFrame
	:param sort: key from ``SORT_COLUMNS`` (anything else keeps the price order)
	:type sort: str
	:param direction: ``asc`` or ``desc``
	:type direction: str
	:return: sorted offers
	:rtype: pd.DataFrame
	"""
	column = SORT_COLUMNS.get(sort)
	if column is None or column not in offers.columns:
		return offers
	return offers.sort_values(column, ascending=direction != "desc", kind="stable", na_position="last")


def _query(params: dict[str, str]) -> str:
	"""Encode non-empty parameters as a query string.

	:param params: parameters
	:type params: dict[str, str]
	:return: query string without the leading ``?``
	:rtype: str
	"""
	return urlencode({k: v for k, v in params.items() if v not in ("", None)})


def _load(sid: str, key: str) -> tuple[dict, pd.DataFrame]:
	"""Resolve and load a dataset of this session, or answer 404.

	:param sid: session id
	:type sid: str
	:param key: dataset key
	:type key: str
	:return: the session's datasets and the chosen one, missing values marked
	:rtype: tuple[dict, pd.DataFrame]
	"""
	if not DEMO_DB.exists():
		ensure_demo_db()
	datasets = list_datasets(sid)
	path = datasets.get(key)
	if path is None:
		raise HTTPException(status_code=404, detail="Unknown dataset")
	return datasets, mark_missing_values(load_products_with_suppliers(path))


@router.get("/explore", response_class=HTMLResponse)
def explore(
	request: Request,
	dataset: str = EXAMPLE_KEY,
	quantity: str = "",
	min_rating: str = "",
	show_unrated: str = "",
	show_unknown_moq: str = "",
	sort: str = "",
	dir: str = "asc",
	sid: str = Depends(session_id),
) -> HTMLResponse:
	datasets, df = _load(sid, dataset)
	qty, qty_error = parse_quantity(quantity)
	rating, rating_error = parse_min_rating(min_rating)
	unavailable = unavailable_columns(df)
	no_ratings = "review_score" in unavailable
	flt = OfferFilter(
		quantity=qty,
		min_rating=None if no_ratings else rating,
		show_unrated=show_unrated == "1",
		show_unknown_moq=show_unknown_moq == "1",
	)
	result = filter_offers(df, flt)
	direction = "desc" if dir == "desc" else "asc"
	offers = _sorted(result.offers, sort, direction)
	show_verified = "verification_mode" not in unavailable
	picks = [
		{"key": p.key, "label": p.label, "rule": p.rule, **_offer_view(p.row, show_verified)}
		for p in best_picks(result.offers)
	]
	base = {
		"dataset": dataset,
		"quantity": quantity.strip(),
		"min_rating": min_rating.strip(),
		"show_unrated": show_unrated,
		"show_unknown_moq": show_unknown_moq,
		"sort": sort if sort in SORT_COLUMNS else "",
		"dir": direction,
	}
	headers = []
	for key, label in COLUMNS:
		active = base["sort"] == key
		headers.append(
			{
				"label": label,
				"url": "/explore?" + _query({**base, "sort": key, "dir": "desc" if active and direction == "asc" else "asc"}),
				"arrow": (" ▼" if direction == "desc" else " ▲") if active else "",
			}
		)
	context = {
		"empty_dataset": df.empty,
		"cov": {k: round(v * 100) for k, v in coverage(df).items()},
		"no_ratings": no_ratings,
		"picks": picks,
		"rows": [_offer_view(r, show_verified) for _, r in offers.iterrows()],
		"result": result,
		"show_verified": show_verified,
		"headers": headers,
		"unrated_url": "/explore?" + _query({**base, "show_unrated": "1"}),
		"unknown_moq_url": "/explore?" + _query({**base, "show_unknown_moq": "1"}),
		"has_quantity": qty is not None,
		"form": base,
		"qty_error": qty_error,
		"rating_error": rating_error,
		"download_url": "/explore/download?" + _query({"dataset": dataset}),
	}
	if request.headers.get("HX-Request") == "true" and request.headers.get("HX-Target", "results") == "results":
		return render(request, "_explore_results.html", nav_active="explore", oob=True, **context)
	return render(request, "explore.html", nav_active="explore", datasets=list(datasets), oob=False, **context)


_UNSAFE_FILENAME = re.compile(r"[^\w .()-]")


def _csv_safe(value: object) -> object:
	"""Neutralise spreadsheet formulas in text cells.

	:param value: cell value
	:type value: object
	:return: the value, prefixed with ``'`` if it would be read as a formula
	:rtype: object
	"""
	if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
		return "'" + value
	return value


@router.get("/explore/download")
def download(dataset: str = EXAMPLE_KEY, sid: str = Depends(session_id)) -> Response:
	_, df = _load(sid, dataset)
	df = df.rename(columns={"alibaba_guranteed": "marketplace_guaranteed"})
	for column in df.columns:
		if pd.api.types.is_object_dtype(df[column]) or pd.api.types.is_string_dtype(df[column]):
			df[column] = df[column].map(_csv_safe)
	filename = _UNSAFE_FILENAME.sub("_", dataset)
	return Response(
		df.to_csv(index=False),
		media_type="text/csv",
		headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
	)
