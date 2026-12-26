"""PickMySupplier — multi-page Streamlit app: scrape, validate, browse, and
ask natural-language questions about product/supplier data.

Four pages via st.navigation: Accueil (landing), Explorer (dataset picker +
NL search + charts), Scraper (live scraping + demo data), Aide (onboarding
guide). Replaces the old CLI (commands.py) and MCP server (mcp_server.py).
Run with: streamlit run app.py
"""

from __future__ import annotations

import json
import shutil
import uuid
from threading import Lock
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from loguru import logger
from sqlmodel import SQLModel

from sourcing_intel_cli.chart_builder import (
	build_bar_option,
	build_box_option,
	build_chart,
	build_histogram_option,
	build_map_option,
	build_scatter_option,
	chart_data_table,
	render_echarts_html,
	suggest_chart_type,
)
from sourcing_intel_cli.data_coverage import (
	FIELD_LABELS,
	example_questions,
	mark_missing_values,
	missing_share,
	unavailable_columns,
	unavailable_fields_mentioned,
)
from sourcing_intel_cli.data_quality import (
	run_quality_checks,
	write_quality_report,
)
from sourcing_intel_cli.datasets import (
	DB_PREFIX,
	cleanup_stale_sessions,
	dataset_label,
	discover_databases,
	safe_child,
	slugify,
)
from sourcing_intel_cli.demo_data import generate_demo_data
from sourcing_intel_cli.engine_and_database import (
	add_products_to_db,
	add_suppliers_to_db,
	create_db_engine,
	save_all_changes,
)
from sourcing_intel_cli.nl_search import apply_query_spec, build_query_spec
from sourcing_intel_cli.proxies_providers import (
	DEFAULT_SCRAPE_MODE,
	SCRAPE_MODES,
	ScrapingBeeKeyError,
	ScrapingBeeProxyProvider,
	TargetSiteBlockedError,
	other_mode,
)
from sourcing_intel_cli.product_naming import summarize_product_names
from sourcing_intel_cli import MOVED_TO_URL
from sourcing_intel_cli.scrape_from_disk import PageParser
from sourcing_intel_cli.rankings import ranking_chart, with_ranking_metric
from sourcing_intel_cli.site_move import normalize_moved_to_url
from sourcing_intel_cli.typed_datas import ProductDict, SupplierDict


# ---------------------------------------------------------------------------
# Session identity
# ---------------------------------------------------------------------------


def _get_session_id() -> str:
	"""Stable per-visit identifier used to namespace a visitor's scraped data.

	Generated once per Streamlit session and cached in `st.session_state` —
	scraped HTML and per-search databases are stored under
	`sessions/<session_id>/` so one visitor never sees another's data (see
	docs/superpowers/specs/2026-09-05-session-scoped-data-isolation-design.md).

	:return: A short hex id, stable for the lifetime of this browser session.
	:rtype: str
	"""
	return st.session_state.setdefault("session_id", uuid.uuid4().hex[:12])


# ---------------------------------------------------------------------------
# Data access (read-only for the search/charts section)
# ---------------------------------------------------------------------------


@st.cache_data
def load_products_with_suppliers(db_path: Path) -> pd.DataFrame:
	"""Read products joined with suppliers from the given SQLite DB.

	Read-only: a plain SELECT via pandas, never a write path. This is what
	backs both the charts and the natural-language search — the same
	structural guarantee the old CSV-only ai-agent had (no direct DB access
	from a natural-language query), just without the extra CSV export step.

	Cached by `db_path` — `page_explorer()` calls this on every rerun
	(every widget interaction on the page, not just on dataset switch), so
	without caching a single search's whole table gets re-read from disk on
	every keystroke in the NL search box. `_validate_and_insert` calls
	`st.cache_data.clear()` after every write, so a re-scrape of the same
	keywords (same `db_path`) can't serve stale cached rows.

	:param db_path: Path to the database file to read from — one per search,
		see `discover_databases`.
	:type db_path: Path
	:return: DataFrame with one row per product, joined to its supplier. Empty
		DataFrame if the database doesn't exist.
	:rtype: pd.DataFrame
	"""
	if not db_path.exists():
		return pd.DataFrame()

	import sqlite3

	query = """
      SELECT Product.name as product_name,
      Product.short_name as short_name,
      Product.min_price as min_price,
      Product.max_price as max_price,
      Product.minimum_to_order as minimum_to_order,
      Product.product_score as product_score,
      Product.review_count as review_count,
      Product.review_score as review_score,
      Product.trade_product as trade_product,
      Product.alibaba_guranteed as alibaba_guranteed,
      Product.certifications as certifications,
      Product.ordered_or_sold as ordered_or_sold,
      Product.shipping_time_score as shipping_time_score,
      Product.is_full_promotion as is_full_promotion,
      Product.is_customizable as is_customizable,
      Product.is_instant_order as is_instant_order,
      Supplier.name as supplier_name,
      Supplier.country_name as country_name,
      Supplier.sopi_level as sopi_level,
      Supplier.years_as_gold_supplier as years_as_gold_supplier,
      Supplier.supplier_service_score as supplier_service_score,
      Supplier.verification_mode as verification_mode
      FROM Product
      JOIN Supplier ON Product.supplier_id = Supplier.id"""
	with sqlite3.connect(db_path) as con:
		return pd.read_sql_query(query, con)


@st.cache_resource
def _load_world_geojson() -> dict:
	"""Load the world map GeoJSON used by the "map" chart type, once per session.

	~1MB of polygon data — cached so it's read from disk once, not on every
	Streamlit rerun. Sourced from Apache ECharts' own map examples (see
	`sourcing_intel_cli/chart_builder.py`'s `build_map_option` docstring for
	why the region names are English while this project's data is French).

	:return: The parsed GeoJSON `FeatureCollection`.
	:rtype: dict
	"""
	path = Path(__file__).parent / "sourcing_intel_cli" / "world_map.json"
	with open(path, encoding="utf-8") as f:
		return json.load(f)


def _validate_and_insert(
	raw_suppliers: list[SupplierDict],
	raw_products: list[ProductDict],
	db_name: str,
	report_path: str | None = None,
) -> None:
	"""Run the quality agent then write clean rows to the DB, with Streamlit feedback.

	Shared by the live scraper and the demo dataset loader so both sources go
	through the exact same validation/insertion path.

	:param raw_suppliers: Suppliers straight from the source (scraper or demo data).
	:type raw_suppliers: list[SupplierDict]
	:param raw_products: Products straight from the source (scraper or demo data).
	:type raw_products: list[ProductDict]
	:param db_name: Database name (without `.sqlite`) to write to — one per
		search, so different searches' results never mix.
	:type db_name: str
	:param report_path: Where to write the quality report JSON. `None` (the
		default, used by the demo dataset loader — non-sensitive, shared data)
		keeps `write_quality_report`'s own default, a single shared
		`data_quality_report.json` at the project root. The live-scrape call
		site passes a `sessions/<session_id>/...` path instead, since that
		file is otherwise the last scrape-derived artifact written outside a
		visitor's own session directory.
	:type report_path: str | None
	"""
	with st.spinner("Running data quality checks..."):
		suppliers, products, issues = run_quality_checks(raw_suppliers, raw_products)
		if report_path:
			Path(report_path).parent.mkdir(parents=True, exist_ok=True)
			write_quality_report(issues, path=report_path)
		else:
			write_quality_report(issues)

	if issues:
		st.warning(f"{len(issues)} row(s) rejected by the quality agent — see details below.")
		with st.expander("Rejection details"):
			st.dataframe(
				pd.DataFrame(
					[
						{"entity": i.entity, "id": i.identifier, "field": i.field, "reason": i.reason}
						for i in issues
					]
				)
			)
	else:
		st.success("No quality issues detected.")

	if not suppliers and not products:
		st.error("Everything was rejected, nothing to insert.")
		st.stop()

	if products:
		with st.spinner("Summarizing product names that are too long..."):
			short_names = summarize_product_names([p["name"] for p in products])
			for product in products:
				product["short_name"] = short_names[product["name"]]

	with st.spinner("Writing to the database..."):
		try:
			engine = create_db_engine(db_name=db_name)
			save_all_changes(engine_db=engine, sql_model=SQLModel)
			add_suppliers_to_db(suppliers=suppliers, engine_db=engine)
			add_products_to_db(products=products, engine_db=engine)
		except Exception as e:  # noqa: BLE001
			logger.exception("Database write failed")
			st.error(f"The database write failed: {e}\n\nSee logs/app.log for details.")
			st.stop()

	st.success(f"{len(suppliers)} supplier(s) and {len(products)} product(s) added.")
	st.cache_data.clear()


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


_DEMO_LABEL = "demo (shared)"
_DEMO_DB = Path(f"{DB_PREFIX}_demo.sqlite")


@st.cache_resource
def _demo_lock():
	"""Serialize first-time creation of the shared sample in this process."""
	return Lock()


def _open_demo() -> None:
	with _demo_lock():
		if not _DEMO_DB.exists() or load_products_with_suppliers(_DEMO_DB).empty:
			suppliers, products = generate_demo_data()
			_validate_and_insert(suppliers, products, db_name=f"{DB_PREFIX}_demo")
	st.session_state["open_demo"] = True
	st.switch_page(PAGE_EXPLORER)


def page_accueil() -> None:
	"""Offer a key-free first visit and a separate path for live searches."""
	st.title("PickMySupplier")
	st.subheader("Compare suppliers, prices and order sizes")
	st.write("Ask a question in your own words, compare offers on a chart and export the data.")
	demo, live = st.columns(2)
	with demo.container(border=True):
		st.caption("SAMPLE DATA")
		st.subheader("Try the demo")
		st.write("Explore 80 products from 15 fictional suppliers. No API key needed.")
		if st.button("Explore demo data", type="primary", width="stretch"):
			_open_demo()
	with live.container(border=True):
		st.caption("LIVE DATA")
		st.subheader("Start a search")
		st.write("Collect offers for a product using your own ScrapingBee key.")
		st.page_link(PAGE_SCRAPER, label="Open scraper", icon="🔍")
	if st.session_state.get("sb_quota_exhausted"):
		st.warning("Check your ScrapingBee key and remaining credits. The demo is still available.")
	st.page_link(PAGE_EXPLORER, label="Explore existing datasets")
	st.page_link(PAGE_AIDE, label="Usage guide")
	st.caption("Educational portfolio project · Sample offers are fictional.")


def page_explorer() -> None:
	"""Dataset picker + natural-language search + charts."""
	st.title("Explore")
	session_id = _get_session_id()
	databases = discover_databases(root=Path(f"sessions/{session_id}/db"))
	demo_db = _DEMO_DB
	demo_db_exists = demo_db.exists()

	if not databases and not demo_db_exists:
		st.info("Try the sample catalog or start a search with your ScrapingBee key.")
		if st.button("Explore demo data", type="primary"):
			_open_demo()
		st.page_link(PAGE_SCRAPER, label="Open scraper")
		return

	# The shared demo dataset gets its own distinct label, built directly
	# rather than via `dataset_label(demo_db)` — that would just return
	# "demo", which collides with (and, since it's added last, silently
	# overwrites in this dict) a visitor's own session-scoped search for the
	# literal keyword "demo".
	dataset_labels = {dataset_label(p): p for p in databases}
	if demo_db_exists:
		dataset_labels[_DEMO_LABEL] = demo_db
	if st.session_state.pop("open_demo", False) and demo_db_exists:
		st.session_state["explore_dataset"] = _DEMO_LABEL
	selected_label = st.selectbox(
		"Dataset to explore",
		list(dataset_labels.keys()),
		key="explore_dataset",
		help="Each search has its own database — choose which one to explore.",
	)
	if selected_label == _DEMO_LABEL:
		st.caption("Demo · Fictional products and suppliers. Prices are illustrative.")
	df = load_products_with_suppliers(dataset_labels[selected_label])

	if df.empty:
		st.info("This dataset is empty.")
		return

	# Blank ratings (stored as 0) and an "unknown" verification status
	# become real missing values, skipped by every average and chart instead
	# of being counted as 0/5 — see data_coverage.py.
	df = mark_missing_values(df)
	unavailable = unavailable_columns(df)
	blank_shares = missing_share(df)

	st.download_button(
		"⬇️ Download this dataset (CSV)",
		data=df.to_csv(index=False).encode("utf-8"),
		file_name=f"{selected_label}.csv",
		mime="text/csv",
		help="The raw dataset shown below — products joined to their supplier.",
	)

	if unavailable or blank_shares:
		notes = []
		if unavailable:
			notes.append(
				"**Not available in this dataset:** "
				+ ", ".join(FIELD_LABELS[col] for col in unavailable)
				+ " — the source doesn't provide them, so they're left out of "
				"the charts and example questions."
			)
		if blank_shares:
			notes.append(
				"**Partly blank:** "
				+ ", ".join(
					f"{FIELD_LABELS[col]} ({share:.0%} of rows)" for col, share in blank_shares.items()
				)
				+ " — the site leaves some ratings empty; they're treated as "
				"missing (not as 0), so they don't drag averages down."
			)
		st.info("ℹ️ " + "\n\n".join(notes))

	tab_search, tab_charts = st.tabs(["💬 Natural-language search", "📊 Charts"])

	with tab_search:
		st.info(
			"🧑‍💼 **Put yourself in the shoes of an entrepreneur who wants to source a "
			"product on Alibaba.** You have hundreds of suppliers in front of you, all with "
			"different prices, ratings, and guarantees — you want to find the best "
			"suppliers, at the best price, without spending hours comparing rows by hand. "
			"That's exactly what this search does: ask your question in plain language, "
			"it filters/sorts the data for you."
		)

		with st.expander("📋 Available fields in the data"):
			product_fields = {
				"product_name": "full product name (sometimes long)",
				"short_name": "shortened version, more readable in a table/chart",
				"min_price": "lowest price of the range (USD)",
				"max_price": "highest price of the range (USD)",
				"minimum_to_order": "minimum order quantity (MOQ)",
				"product_score": "product rating (out of 5)",
				"review_count": "number of reviews",
				"review_score": "average review rating (out of 5)",
				"trade_product": "covered by Trade Assurance (true/false)",
				"alibaba_guranteed": "covered by the marketplace's own guarantee (true/false)",
				"certifications": "certifications the product holds",
				"ordered_or_sold": "units already ordered/sold",
				"shipping_time_score": "shipping speed rating",
				"is_full_promotion": "on promotion (true/false)",
				"is_customizable": "customizable (true/false)",
				"is_instant_order": "can be ordered instantly (true/false)",
			}
			supplier_fields = {
				"supplier_name": "supplier name",
				"country_name": "supplier's country",
				"sopi_level": "performance level (0 to 5)",
				"years_as_gold_supplier": "years as a Gold Supplier",
				"supplier_service_score": "service rating (out of 5)",
				"verification_mode": "how the supplier was verified",
			}

			def _field_lines(fields: dict[str, str]) -> str:
				lines = []
				for name, description in fields.items():
					if name in unavailable:
						lines.append(f"- ~~`{name}`~~ — *not available in this dataset*")
					else:
						lines.append(f"- `{name}` — {description}")
				return "\n".join(lines)

			col_product, col_supplier = st.columns(2)
			with col_product:
				st.markdown("**Product**\n\n" + _field_lines(product_fields))
			with col_supplier:
				st.markdown("**Supplier**\n\n" + _field_lines(supplier_fields))
			st.caption(
				"Each row = one product linked to its supplier — you can combine "
				"criteria from both sides in the same question."
			)

		st.markdown(
			"**Example questions to ask** — the chart in parentheses is the one "
			"\"Auto\" actually picks for this phrasing (verified, not just indicative):"
		)
		# Only questions this dataset can really answer, filled with values
		# present in it (most common country/certification).
		st.markdown(
			"\n".join(
				f"- *{question}* ("
				+ (
					'Table — pick "Table only" from the menu, "Auto" shows a bar chart for this phrasing'
					if chart == "Table"
					else chart
				)
				+ ")"
				for question, chart in example_questions(df, unavailable)
			)
		)

		query = st.text_input(
			"Ask your question about products/suppliers",
			placeholder="e.g. what are the 5 best-rated suppliers in China?",
		)
		chart_type_labels = {
			"Auto (based on the question)": "auto",
			"Table only": "none",
			"Histogram": "histogram",
			"Bar": "bar",
			"Box plot": "box",
			"Scatter": "scatter",
			"World map": "map",
		}
		chart_type_choice = st.selectbox("Chart type", list(chart_type_labels.keys()))

		if "nl_search_running" not in st.session_state:
			st.session_state["nl_search_running"] = False

		# Two-phase click handling: the click itself only sets a flag and
		# triggers an immediate rerun, which commits the flag to
		# session_state *before* the slow Groq call starts. A rapid second
		# click during that call finds the button already `disabled=True` on
		# render, instead of interrupting the in-flight rerun and silently
		# producing nothing (Streamlit cancels an in-progress run when a new
		# widget interaction arrives, so without this guard, rapid clicks
		# raced each other and only a click spaced out from the others ever
		# reached the chart-rendering code below).
		if st.button(
			"Search", disabled=(not query) or st.session_state["nl_search_running"]
		):
			st.session_state["nl_search_running"] = True
			st.rerun()

		if st.session_state["nl_search_running"]:
			with st.spinner("Searching..."):
				try:
					# The LLM only ever returns a small filter/sort/select spec — we
					# execute it ourselves with pandas. No LLM-generated code runs.
					spec = with_ranking_metric(build_query_spec(query, df), df)
					result = apply_query_spec(df, spec)
				except RuntimeError as e:
					st.session_state["nl_search_running"] = False
					st.error(str(e))
					st.stop()
				except Exception:  # noqa: BLE001
					st.session_state["nl_search_running"] = False
					logger.exception("Natural-language search failed")
					st.error(
						"The search failed. Try rephrasing your question, "
						"or try again later if the problem persists."
					)
					st.stop()
			st.session_state["nl_search_running"] = False

			# The search silently drops a filter it can't apply, so without
			# this, "verified suppliers" on a dataset with no verification
			# data would list every supplier as if they had all been checked.
			mentioned = unavailable_fields_mentioned(query, unavailable)
			if mentioned:
				st.warning(
					"⚠️ This dataset has no "
					+ ", ".join(FIELD_LABELS[col] for col in mentioned)
					+ " — that part of your question can't be applied, so the "
					"results below ignore it."
				)

			# A nonsense/off-topic question still gets syntactically valid
			# JSON back from Groq (JSON mode guarantees that, not semantic
			# relevance) — apply_query_spec then silently no-ops every
			# filter/column/sort that doesn't match a real column rather
			# than raising, so `result` ends up as the full, unfiltered
			# dataset instead of empty. Left unchecked, that used to reach
			# build_chart/render_echarts_html with no clear signal to the user that
			# their question wasn't understood — flagging it here instead.
			spec_is_empty = (
				not spec.get("filters")
				and not spec.get("columns")
				and spec.get("sort_by") not in df.columns
			)
			if spec_is_empty:
				st.info(
					"I didn't understand that question — try mentioning a "
					"specific criterion (price, score, country, supplier...)."
				)
			elif result.empty:
				st.warning("No results for this question.")
			else:
				chart_type = chart_type_labels[chart_type_choice]
				resolved_type = suggest_chart_type(query) if chart_type == "auto" else chart_type
				metric = spec.get("sort_by")
				option = ranking_chart(result, metric) if resolved_type == "bar" else None
				if option is None and resolved_type != "none":
					option = build_chart(result, resolved_type, title=query, metric_col=metric)
				if option is not None:
					# The map's GeoJSON is passed separately from the option
					# dict — render_echarts_html's map_name/map_geojson is how
					# ECharts learns what "world" (referenced in
					# option["series"][0]["map"]) actually resolves to.
					map_kwargs = (
						{"map_name": "world", "map_geojson": _load_world_geojson()}
						if resolved_type == "map"
						else {}
					)
					components.html(
						render_echarts_html(option, height="500px", **map_kwargs), height=500
					)
					with st.expander("View chart data"):
						# When the chart aggregates (bars averaged per
						# category, map counted per country), show what is
						# actually plotted first — the raw rows alone hid
						# what each bar/region stands for.
						plotted = chart_data_table(result, resolved_type, metric_col=spec.get("sort_by"))
						if plotted is not None:
							st.dataframe(plotted, use_container_width=True, hide_index=True)
							st.caption(f"Underlying rows ({len(result)})")
						st.dataframe(result, use_container_width=True)
				else:
					if resolved_type != "none":
						st.caption(
							f"Not enough suitable columns for a \"{resolved_type}\" chart "
							"with this result — showing a table instead."
						)
					st.dataframe(result, use_container_width=True)
		st.caption(
			"This search only reads an in-memory copy of the data (read-only) — "
			"never writes to the database from a natural-language query."
		)

	with tab_charts:
		col1, col2 = st.columns(2)
		with col1:
			option_price = build_histogram_option(df, "min_price", "Distribution of minimum prices")
			components.html(render_echarts_html(option_price, height="500px"), height=500)
		with col2:
			if "supplier_service_score" in unavailable:
				st.info(
					"Top suppliers by service score: not available — this dataset "
					"has no supplier service ratings."
				)
			else:
				top_suppliers = (
					df.dropna(subset=["supplier_service_score"])
					.groupby("supplier_name")["supplier_service_score"]
					.mean()
					.sort_values(ascending=False)
					.head(10)
					.reset_index()
				)
				option_suppliers = build_bar_option(
					top_suppliers,
					"supplier_name",
					"supplier_service_score",
					"Top 10 suppliers by service score",
					horizontal=True,
				)
				components.html(render_echarts_html(option_suppliers, height="500px"), height=500)

		option_country = build_box_option(
			df, "country_name", "min_price", "Price distribution by supplier country"
		)
		components.html(render_echarts_html(option_country, height="500px"), height=500)

		col3, col4 = st.columns(2)
		with col3:
			option_reliability = build_scatter_option(
				df, "review_count", "review_score", "Review score vs. number of reviews"
			)
			components.html(render_echarts_html(option_reliability, height="500px"), height=500)
		with col4:
			# Trade Assurance isn't provided by live scrapes: an all-0% chart
			# would read as "no supplier offers it". Product rating by
			# country instead, when the dataset has it.
			if "trade_product" not in unavailable:
				trade_coverage = (
					df.groupby("country_name")["trade_product"]
					.mean()
					.mul(100)
					.sort_values(ascending=False)
					.head(10)
					.reset_index()
				)
				option_trade = build_bar_option(
					trade_coverage,
					"country_name",
					"trade_product",
					"Trade Assurance coverage by country (%)",
					horizontal=True,
				)
				components.html(render_echarts_html(option_trade, height="500px"), height=500)
			elif "product_score" not in unavailable:
				score_by_country = (
					df.dropna(subset=["product_score"])
					.groupby("country_name")["product_score"]
					.mean()
					.sort_values(ascending=False)
					.head(10)
					.reset_index()
				)
				option_score = build_bar_option(
					score_by_country,
					"country_name",
					"product_score",
					"Average product rating by country",
					horizontal=True,
				)
				components.html(render_echarts_html(option_score, height="500px"), height=500)
			else:
				st.info("Trade Assurance coverage: not available in this dataset.")

		# One row per supplier, not per product — value_counts() in
		# build_map_option would otherwise count a supplier once per product
		# they list, inflating countries with a few prolific suppliers.
		supplier_counts = df.drop_duplicates("supplier_name")
		option_map = build_map_option(supplier_counts, "country_name", "Suppliers by country")
		components.html(
			render_echarts_html(
				option_map, height="500px", map_name="world", map_geojson=_load_world_geojson()
			),
			height=500,
		)


def _retry_with_mode(mode: str) -> None:
	"""Button callback: switch the scrape mode and relaunch the scrape.

	Runs before the rerun, so it can still set the mode radio's value.

	:param mode: The `SCRAPE_MODES` key to switch to.
	:type mode: str
	"""
	st.session_state["scrape_mode"] = mode
	st.session_state["scrape_retry"] = True


def _offer_other_mode(failed_mode: str, reason: str) -> None:
	"""Tell the visitor a scrape mode failed and offer the other one.

	:param failed_mode: The `SCRAPE_MODES` key that failed.
	:type failed_mode: str
	:param reason: What went wrong, in one sentence.
	:type reason: str
	"""
	failed = SCRAPE_MODES[failed_mode]
	other = SCRAPE_MODES[other_mode(failed_mode)]
	st.session_state.setdefault("failed_scrape_modes", set()).add(failed_mode)
	st.error(
		f"**{failed.label}** mode didn't work: {reason} The scrape stopped "
		f"after the first page to save your credits ({failed.credits_per_page} "
		"credits spent)."
	)
	if other.key in st.session_state["failed_scrape_modes"]:
		st.info(
			f"**{other.label}** mode already failed in this session too — the "
			"marketplace is probably blocking automated access right now. Try "
			"again later, or load the demo dataset below."
		)
		return
	st.info(
		f"💡 Try **{other.label}** mode instead: {other.credits_per_page} "
		f"credits/page, about {other.products_per_page} products — "
		f"{other.gains} ({other.lacks})."
	)
	st.button(
		f"🔁 Retry with {other.label} mode",
		on_click=_retry_with_mode,
		args=(other.key,),
		type="primary",
	)


def page_scraper() -> None:
	"""Live scraping controls, demo dataset loader, and the required ScrapingBee key field."""
	st.title("Scraper")

	if st.session_state.get("sb_quota_exhausted"):
		st.warning(
			"⚠️ Your ScrapingBee key isn't working (out of credits, "
			"or invalid/expired) — check your ScrapingBee account or try again later."
		)

	st.subheader("1. Get your free ScrapingBee key")
	st.caption(
		"There's no shared key on this site — each visitor scrapes with "
		"their own free ScrapingBee account, so your searches never "
		"compete with anyone else's quota."
	)
	st.link_button("Get a free key at scrapingbee.com →", "https://www.scrapingbee.com")
	user_scrapingbee_key = st.text_input(
		"Your ScrapingBee key",
		type="password",
		help="See the Help page for step-by-step instructions to find it, for free.",
		key="user_scrapingbee_key",
	)

	st.subheader("2. Scrape")
	keywords = st.text_input("Keywords", placeholder="e.g. wireless earbuds", key="scrape_keywords")
	failed_modes = st.session_state.get("failed_scrape_modes", set())

	def _mode_label(key: str) -> str:
		mode = SCRAPE_MODES[key]
		blocked = " — ⚠️ failed earlier in this session" if key in failed_modes else ""
		return f"{mode.label} · {mode.credits_per_page} credits/page{blocked}"

	# Default set through session_state (not `index=`) because the "Retry
	# with the other mode" button also sets this key — Streamlit warns when
	# a widget gets both.
	st.session_state.setdefault("scrape_mode", DEFAULT_SCRAPE_MODE)
	mode_key = st.radio(
		"Scraping mode",
		list(SCRAPE_MODES),
		format_func=_mode_label,
		key="scrape_mode",
		help=(
			"Two routes to the same search results. The marketplace sometimes "
			"blocks one of them — if that happens, the app suggests the other."
		),
	)
	mode = SCRAPE_MODES[mode_key]
	st.caption(f"✅ {mode.gains[0].upper()}{mode.gains[1:]} · ❌ {mode.lacks[0].upper()}{mode.lacks[1:]}")
	page_results = st.number_input(
		"Number of pages",
		min_value=1,
		max_value=50,
		value=1,
		key="scrape_pages",
		help=f"About {mode.products_per_page} products per page in this mode.",
	)
	st.caption(
		f"💳 Estimated cost: {int(page_results)} page(s) × {mode.credits_per_page} "
		f"credits = **{int(page_results) * mode.credits_per_page} ScrapingBee credits** "
		"(the scrape stops early, at no extra cost, if the marketplace blocks it)."
	)

	if not user_scrapingbee_key:
		st.caption("⚠️ Enter your ScrapingBee key above to enable scraping.")

	# Set by the "Retry with the other mode" button (see `_offer_other_mode`).
	retry = st.session_state.pop("scrape_retry", False)
	clicked = st.button(
		"Scrape live", type="primary", disabled=not keywords or not user_scrapingbee_key
	)
	if (clicked or retry) and keywords and user_scrapingbee_key:
		session_id = _get_session_id()
		slug = slugify(keywords)
		# `safe_child` on top of `slugify`: this folder is deleted right
		# below, so it must never resolve outside this visitor's folder.
		save_in_folder = str(safe_child(Path(f"sessions/{session_id}/scraped_pages"), slug))
		# A previous attempt in another mode may have left its pages there.
		shutil.rmtree(save_in_folder, ignore_errors=True)

		with st.spinner(f"Scraping in {mode.label} mode (can take a few minutes)..."):
			try:
				ScrapingBeeProxyProvider.sync_scraper(
					save_in=save_in_folder,
					key_words=keywords,
					page_results=int(page_results),
					api_key=user_scrapingbee_key or None,
					mode=mode_key,
				)
				# A prior failed attempt (this session) may have latched
				# sb_quota_exhausted on — clear it now that a scrape with
				# this key actually went through, so the warning banner
				# doesn't keep showing on every page after the key is fixed.
				st.session_state["sb_quota_exhausted"] = False
			except ScrapingBeeKeyError as e:
				logger.warning(f"ScrapingBee key problem: {e}")
				st.session_state["sb_quota_exhausted"] = True
				if e.reason == "quota":
					st.error(
						"Your ScrapingBee key has no credits left. Check your "
						"ScrapingBee dashboard — free credits are limited — or load "
						"the demo dataset below."
					)
				else:
					st.error(
						"Your ScrapingBee key was refused (invalid, expired, or "
						"revoked). Copy it again from your ScrapingBee dashboard."
					)
				st.stop()
			except TargetSiteBlockedError as e:
				logger.warning(f"Target site blocked the scrape: {e}")
				_offer_other_mode(e.mode, "the marketplace answered with a captcha instead of results.")
				st.stop()
			except Exception:  # noqa: BLE001
				logger.exception("Scraping failed")
				st.error("The scrape failed. See logs/app.log for details.")
				st.stop()

		with st.spinner("Analyzing pages..."):
			try:
				page_parser = PageParser(targeted_folder=save_in_folder)
				raw_suppliers = page_parser.detected_suppliers()
				raw_products = page_parser.detected_products()
			except Exception:  # noqa: BLE001
				logger.exception("Page parsing failed")
				st.error("Analyzing the scraped pages failed. See logs/app.log for details.")
				st.stop()

		if not raw_products:
			# Pages came back, but with nothing we can read: the marketplace
			# probably changed this route's structure.
			logger.warning(f"No products found in {mode_key} mode for {keywords!r}")
			_offer_other_mode(
				mode_key, "the pages came back, but no product could be read from them."
			)
			st.stop()
		st.session_state.get("failed_scrape_modes", set()).discard(mode_key)

		_validate_and_insert(
			raw_suppliers,
			raw_products,
			db_name=f"sessions/{session_id}/db/{DB_PREFIX}_{slug}",
			report_path=f"sessions/{session_id}/data_quality_report.json",
		)

	st.divider()
	st.caption(
		"The target site sometimes changes structure and can break live "
		"scraping — use the demo dataset to explore the app without depending on the site."
	)
	if st.button("Load the demo dataset"):
		_open_demo()


def page_aide() -> None:
	"""Onboarding guide: free ScrapingBee key, data architecture, how to use the app."""
	st.title("❓ Help")

	st.header("1. Get your free ScrapingBee key")
	st.markdown(
		"""
		There's no shared scraping key on this site — every visitor needs
		their own, free ScrapingBee account. It's the first step, before
		you can run any live search:

		1. Go to [scrapingbee.com](https://www.scrapingbee.com) and create a
		   free account (email + password, or via Google/GitHub).
		2. Once logged in, your dashboard shows your API key at the
		   top of the page, under **API Key** — copy it with the icon next to it.
		3. The free plan includes a number of trial credits (check the
		   exact amount on their pricing page, it can change). The cost
		   depends on the scraping mode you pick on the **Scraper** page:
		   - **Search API** — 10 credits per page (about 40 products, with
		     every rating and certification names);
		   - **Results page** — 75 credits per page (about 60 products,
		     with the supplier "verified" badge).

		   If the marketplace blocks one mode, the app stops at the first
		   page and suggests the other one.
		4. Come back to the **Scraper** page on this site and paste your key into the
		   *"Your ScrapingBee key"* field — the *"Scrape live"* button
		   stays disabled until you do.
		"""
	)

	st.header("2. How the data is organized")
	st.markdown(
		"""
		Every search you run (a set of keywords) creates its **own
		database** — a separate file, named after your search.
		Results from two different searches never mix.

		On the **Explore** page, the *"Dataset to
		explore"* selector lets you pick which of your past searches
		to look at — including the demo dataset.

		**Your data only lasts for this browser session.** Refreshing the
		page or coming back later starts a new session, and your previous
		searches won't show up in the selector anymore — re-run the scrape
		if you need that data again. Session data is also automatically
		deleted from the server after 48 hours, whether you're still around
		or not.
		"""
	)

	st.header("3. How to use it")
	st.markdown(
		"""
		**Live scraping vs. demo dataset** — live scraping depends
		on the target site's structure, which changes sometimes; if it breaks,
		use the *"Load the demo dataset"* button on the
		**Scraper** page to explore the app without depending on the site.

		**Asking a natural-language question** — on the **Explore** page,
		describe what you're looking for in a sentence. The question is
		turned into a deterministic filter/sort, never into AI-generated
		code run blindly. A few examples of what you can ask:
		- *"the 5 best-rated suppliers in China"*
		- *"products with a review score above 4.5 but fewer than 10
		  reviews"* — high score, barely any votes, worth a second look
		- *"suppliers in China with Trade Assurance"* (demo dataset only)
		- *"products that support instant order and are customizable"*
		  (demo dataset only — live searches don't include these fields;
		  the **Explore** page lists what each dataset contains)
		- *"the cheapest products with more than 100 units already sold"*

		**Reading the charts** — a histogram shows a distribution
		(e.g. price spread), a bar chart compares
		categories (e.g. top suppliers), a box plot shows the
		spread of prices by group (e.g. by country), a scatter plot
		shows a relationship between two numeric values.
		"""
	)


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------

st.set_page_config(page_title="PickMySupplier", page_icon="🤏🛒", layout="wide")


def _render_moved_page(url: str) -> None:
	"""Show the "site has moved" page used by the old Streamlit Cloud address.

	That address stays online because it's already on the author's CV, but
	the app itself now runs on its own always-on domain. Streamlit Cloud
	offers no server-side redirect, so this tries a client-side one (likely
	blocked by Streamlit's sandboxed iframes, hence wrapped in try/catch)
	and always shows a button as the reliable path.

	:param url: Target URL, already validated by `normalize_moved_to_url`
		(https only, no quote/angle-bracket characters), so it is safe to
		embed in the link and the script below.
	:type url: str
	:return: None
	:rtype: None
	"""
	host = urlsplit(url).hostname
	st.title("🤏🛒 PickMySupplier has moved")
	st.markdown(
		f"The app now lives at **{host}** — always on, no more waiting for it "
		"to wake up."
	)
	st.link_button(f"Go to {host} →", url, type="primary")
	components.html(
		f"<script>try {{ window.top.location.replace({json.dumps(url)}); }} catch (e) {{}}</script>",
		height=0,
	)


_moved_to = normalize_moved_to_url(MOVED_TO_URL)
if _moved_to:
	_render_moved_page(_moved_to)
	st.stop()


@st.cache_resource(ttl=3600)
def _cleanup_stale_sessions_once() -> None:
	"""Run `cleanup_stale_sessions` at most once per hour across all visitors.

	`st.cache_resource` caches at the process level (shared by every
	visitor, unlike `st.session_state`) — with a 1-hour TTL this runs the
	disk housekeeping once per hour for the whole site, no matter how many
	concurrent sessions there are, without a separate scheduler.

	Note `st.cache_resource` does NOT cache an exception raised by the
	wrapped function — it would just re-raise on every rerun, for every
	visitor, turning this best-effort housekeeping into a permanent outage.
	`cleanup_stale_sessions` already tolerates the individual filesystem
	errors it can hit, but this `try/except` is defense in depth on top of
	that: best-effort housekeeping must never be able to take the app down.

	:return: None
	:rtype: None
	"""
	try:
		cleanup_stale_sessions()
	except Exception as e:  # noqa: BLE001
		logger.warning(f"Stale-session cleanup failed, continuing without it: {e}")


_cleanup_stale_sessions_once()

PAGE_ACCUEIL = st.Page(page_accueil, title="Home", icon="🏠", default=True)
PAGE_EXPLORER = st.Page(page_explorer, title="Explore", icon="🔍")
PAGE_SCRAPER = st.Page(page_scraper, title="Scraper", icon="🕷️")
PAGE_AIDE = st.Page(page_aide, title="Help", icon="❓")

st.sidebar.markdown("## 🤏🛒 PickMySupplier")

pg = st.navigation([PAGE_ACCUEIL, PAGE_EXPLORER, PAGE_SCRAPER, PAGE_AIDE])

st.sidebar.link_button(
	"☕ Support on Ko-fi", "https://ko-fi.com/poneoneo", use_container_width=True
)

pg.run()
