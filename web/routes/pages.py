"""Static-ish pages: Home (showcase), Help, and the world map GeoJSON."""

from functools import lru_cache

import pandas as pd
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from sourcing_intel_cli.chart_builder import (
	build_histogram_option,
	build_map_option,
	build_scatter_option,
)
from sourcing_intel_cli.data_coverage import mark_missing_values
from sourcing_intel_cli.explore_data import load_products_with_suppliers, load_world_geojson
from sourcing_intel_cli.ingest import ensure_demo_db
from sourcing_intel_cli.proxies_providers import DEFAULT_SCRAPE_MODE, SCRAPE_MODES
from loguru import logger

from web.charts import chart_context
from web.rendering import render

router = APIRouter()


def format_duration(seconds: int) -> str:
	"""Format a per-page duration, e.g. ``~1 min 30 s``.

	:param seconds: seconds per page
	:type seconds: int
	:return: human-readable estimate
	:rtype: str
	"""
	minutes, rest = divmod(int(seconds), 60)
	if minutes and rest:
		return f"~{minutes} min {rest} s"
	if minutes:
		return f"~{minutes} min"
	return f"~{rest} s"


def mode_summaries() -> list[dict]:
	"""Describe each scrape mode for the "How it works" step.

	:return: one dict per mode (label, duration, credits, products, flags)
	:rtype: list[dict]
	"""
	return [
		{
			"label": mode.label,
			"duration": format_duration(mode.seconds_per_page),
			"credits": mode.credits_per_page,
			"products": mode.products_per_page,
			"is_default": key == DEFAULT_SCRAPE_MODE,
		}
		for key, mode in SCRAPE_MODES.items()
	]


def _load_demo_df() -> pd.DataFrame:
	"""Read the shared example dataset (created on first use).

	:return: products joined with suppliers, missing values marked
	:rtype: pd.DataFrame
	"""
	return mark_missing_values(load_products_with_suppliers(ensure_demo_db()))


@lru_cache(maxsize=1)
def demo_charts() -> list[dict]:
	"""Build the three Home miniatures once per process.

	:return: chart contexts for ``_chart.html``, each with a ``caption``
	:rtype: list[dict]
	"""
	df = _load_demo_df()
	suppliers = df.drop_duplicates("supplier_name")
	charts = [
		("Price spread", chart_context(build_histogram_option(df, "min_price", "Minimum price (USD)"), height=260, compact=True)),
		(
			"Suppliers by country",
			chart_context(build_map_option(suppliers, "country_name", "Suppliers by country"), height=260, map_name="world", compact=True),
		),
		(
			"Rating vs. reviews",
			chart_context(
				build_scatter_option(df, "review_count", "review_score", "Review score vs. number of reviews"),
				height=260,
				compact=True,
			),
		),
	]
	return [{**ctx, "caption": caption} for caption, ctx in charts]


def warm_demo_charts() -> list[dict]:
	"""Build the Home charts, or return an empty list if the example cannot be built.

	:return: chart contexts, empty on failure (the failure is logged)
	:rtype: list[dict]
	"""
	try:
		return demo_charts()
	except Exception:  # noqa: BLE001
		logger.exception("Could not build the Home example charts")
		return []


@router.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
	return render(request, "home.html", nav_active="home", modes=mode_summaries(), charts=warm_demo_charts())


@router.get("/help", response_class=HTMLResponse)
def help_page(request: Request) -> HTMLResponse:
	return render(request, "help.html", nav_active="help", modes=mode_summaries())


@router.get("/world.json")
def world_json() -> JSONResponse:
	return JSONResponse(load_world_geojson(), headers={"Cache-Control": "public, max-age=86400"})
