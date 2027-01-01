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
from sourcing_intel_cli.chart_builder import (
	build_bar_option,
	build_box_option,
	build_histogram_option,
	build_map_option,
	build_scatter_option,
	country_display_name,
)
from sourcing_intel_cli.data_coverage import example_questions, mark_missing_values, unavailable_columns
from sourcing_intel_cli.explore_data import load_products_with_suppliers
from sourcing_intel_cli.ingest import DEMO_DB, ensure_demo_db
from web import explore_view
from web.charts import chart_context
from web.datasets_web import EXAMPLE_KEY, list_datasets, resolve_dataset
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


def quantity_label(quantity: int | None) -> str:
	"""Text shown next to the slider.

	:param quantity: wanted quantity, None for any
	:type quantity: int | None
	:return: ``Any quantity``, ``1 unit`` or ``50 units``
	:rtype: str
	"""
	if quantity is None:
		return "Any quantity"
	return f"{quantity:,} unit" + ("" if quantity == 1 else "s")


def offer_view(row: pd.Series, show_verified: bool) -> dict:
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
		"country": country_display_name(row["country_name"]),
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


# Example-question chart label -> value of the "Chart" selector.
_CHART_VALUES = {"Bar": "bar", "Histogram": "histogram", "Box plot": "box", "Scatter": "scatter", "World map": "map", "Table": "none"}


def fixed_charts(df: pd.DataFrame, unavailable: list[str]) -> list[dict]:
	"""The always-on charts of a dataset; a chart whose data is missing is replaced or explained.

	:param df: dataset, missing values marked
	:type df: pd.DataFrame
	:param unavailable: output of ``unavailable_columns(df)``
	:type unavailable: list[str]
	:return: one dict per slot: ``chart`` (context of ``_chart.html``) or ``note``
	:rtype: list[dict]
	"""
	if df.empty:
		return []
	# Charts label countries in English; the map looks stored names up itself.
	shown = df.assign(country_name=df["country_name"].map(country_display_name))

	def slot(option: dict, **kwargs: object) -> dict:
		"""One chart slot.

		:param option: option built by ``chart_builder``
		:type option: dict
		:param kwargs: extra ``chart_context`` arguments (e.g. ``map_name``)
		:type kwargs: object
		:return: ``{"chart": context}``
		:rtype: dict
		"""
		return {"chart": chart_context(option, height=380, **kwargs)}

	slots = [slot(build_histogram_option(df, "min_price", "Distribution of minimum prices"))]
	if "supplier_service_score" in unavailable:
		slots.append({"note": "Top suppliers by service score: not available — this dataset has no supplier service ratings."})
	else:
		top = (
			df.dropna(subset=["supplier_service_score"])
			.groupby("supplier_name")["supplier_service_score"]
			.mean()
			.sort_values(ascending=False)
			.head(10)
			.reset_index()
		)
		slots.append(
			slot(build_bar_option(top, "supplier_name", "supplier_service_score", "Top 10 suppliers by service score", horizontal=True))
		)
	slots.append(slot(build_box_option(shown, "country_name", "min_price", "Price distribution by supplier country")))
	slots.append(slot(build_scatter_option(df, "review_count", "review_score", "Review score vs. number of reviews")))
	# Trade Assurance is never provided by live scrapes (an all-0 % chart would
	# read as "nobody offers it"), so fall back to the product rating by country.
	if "trade_product" not in unavailable:
		by_country = shown.groupby("country_name")["trade_product"].mean().mul(100).sort_values(ascending=False).head(10).reset_index()
		slots.append(
			slot(build_bar_option(by_country, "country_name", "trade_product", "Trade Assurance coverage by country (%)", horizontal=True))
		)
	elif "product_score" not in unavailable:
		by_country = (
			shown.dropna(subset=["product_score"]).groupby("country_name")["product_score"].mean().sort_values(ascending=False).head(10).reset_index()
		)
		slots.append(
			slot(build_bar_option(by_country, "country_name", "product_score", "Average product rating by country", horizontal=True))
		)
	else:
		slots.append({"note": "Trade Assurance coverage: not available in this dataset."})
	# One row per supplier, so a supplier with many products is counted once.
	suppliers = df.drop_duplicates("supplier_name")
	slots.append(slot(build_map_option(suppliers, "country_name", "Suppliers by country"), map_name="world"))
	return slots


def _examples(df: pd.DataFrame, unavailable: list[str]) -> list[dict]:
	"""Clickable example questions this dataset can answer.

	:param df: dataset, missing values marked
	:type df: pd.DataFrame
	:param unavailable: output of ``unavailable_columns(df)``
	:type unavailable: list[str]
	:return: ``question``, ``chart`` (label) and ``chart_value`` (selector value)
	:rtype: list[dict]
	"""
	return [
		{"question": q, "chart": label, "chart_value": _CHART_VALUES.get(label, "auto")}
		for q, label in example_questions(df, unavailable, country_label=country_display_name)
	]


def _query(params: dict[str, str]) -> str:
	"""Encode non-empty parameters as a query string.

	:param params: parameters
	:type params: dict[str, str]
	:return: query string without the leading ``?``
	:rtype: str
	"""
	return urlencode({k: v for k, v in params.items() if v not in ("", None)})


def _load(sid: str, key: str) -> pd.DataFrame:
	"""Resolve and load a dataset of this session, or answer 404.

	:param sid: session id
	:type sid: str
	:param key: dataset key
	:type key: str
	:return: the chosen dataset, missing values marked
	:rtype: pd.DataFrame
	"""
	if not DEMO_DB.exists():
		ensure_demo_db()
	path = resolve_dataset(sid, key)
	if path is None:
		raise HTTPException(status_code=404, detail="Unknown dataset")
	return mark_missing_values(load_products_with_suppliers(path))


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
	df = _load(sid, dataset)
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
	shown = explore_view.displayed_offers(df, flt)
	show_verified = "verification_mode" not in unavailable
	picks = best_picks(result.offers)

	def view(row: pd.Series) -> dict:
		return offer_view(row, show_verified)

	moq = df["minimum_to_order"] if "minimum_to_order" in df.columns else pd.Series(dtype=float)
	ticks = explore_view.quantity_ticks(None if moq.dropna().empty else int(moq.max()))
	table = explore_view.table_rows(_sorted(shown, sort, direction), picks, qty, view)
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
				"optional": key in ("product", "country", "years"),
			}
		)
	# A history restore (Back button, page not in htmx's cache) replaces the whole body:
	# it gets the full page, never the results fragment.
	is_results_swap = (
		request.headers.get("HX-Request") == "true"
		and request.headers.get("HX-History-Restore-Request") != "true"
		and request.headers.get("HX-Target", "results") == "results"
	)
	context = {
		"empty_dataset": df.empty,
		"cov": {k: round(v * 100) for k, v in coverage(df).items()},
		"no_ratings": no_ratings,
		"ticks": ticks,
		"tick_index": 0 if qty is None else explore_view.slider_index(ticks, qty) + 1,
		"quantity_label": quantity_label(qty),
		"accepted_count": len(result.offers),
		"wall": explore_view.wall(shown, picks, qty),
		"ranked": explore_view.ranked(result.offers, picks, qty, view),
		"table_rows": table,
		"table_first": explore_view.TABLE_FIRST,
		"has_picks": bool(picks),
		"result": result,
		"show_verified": show_verified,
		"headers": headers,
		"unrated_url": "/explore?" + _query({**base, "show_unrated": "1"}),
		"unknown_moq_url": "/explore?" + _query({**base, "show_unknown_moq": "1"}),
		"has_quantity": qty is not None,
		"quantity": qty,
		"form": base,
		"qty_error": qty_error,
		"rating_error": rating_error,
		"download_url": "/explore/download?" + _query({"dataset": dataset}),
	}
	if not is_results_swap:
		context["fixed_charts"] = fixed_charts(df, unavailable)
		context["examples"] = _examples(df, unavailable)
	if is_results_swap:
		return render(request, "_explore_results.html", nav_active="explore", oob=True, **context)
	count = len(df)

	def dataset_name(key: str, current: bool) -> str:
		"""Name of a dataset in the selector; the open one also says how many offers it has.

		:param key: dataset key
		:type key: str
		:param current: whether it is the open dataset
		:type current: bool
		:return: text of the option
		:rtype: str
		"""
		name = "Example" if key == EXAMPLE_KEY else key
		size = f" · {count:,} offer{'' if count == 1 else 's'}" if current else ""
		return f"{name}{size}, made up" if key == EXAMPLE_KEY else f"{name}{size}"

	return render(
		request, "explore.html", nav_active="explore", datasets=list(list_datasets(sid)), dataset_name=dataset_name, oob=False, **context
	)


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
	df = _load(sid, dataset)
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
