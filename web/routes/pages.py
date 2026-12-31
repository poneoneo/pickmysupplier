"""Static-ish pages: Home (showcase), Help, and the world map GeoJSON."""

from functools import lru_cache

import pandas as pd
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from sourcing_intel_cli.data_coverage import mark_missing_values
from sourcing_intel_cli.explore_data import load_products_with_suppliers, load_world_geojson
from sourcing_intel_cli.ingest import ensure_demo_db
from sourcing_intel_cli.proxies_providers import DEFAULT_SCRAPE_MODE, SCRAPE_MODES
from loguru import logger

from web.home_demo import DEMO_MAX, DEMO_MIN, DEMO_START, DEMO_TICKS, build_home_demo, demo_view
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
	"""Describe each scrape mode for the Help page.

	:return: one dict per mode (label, duration, credits, products)
	:rtype: list[dict]
	"""
	return [
		{
			"label": mode.label,
			"duration": format_duration(mode.seconds_per_page),
			"credits": mode.credits_per_page,
			"products": mode.products_per_page,
		}
		for mode in SCRAPE_MODES.values()
	]


def _load_demo_df() -> pd.DataFrame:
	"""Read the shared example dataset (created on first use).

	:return: products joined with suppliers, missing values marked
	:rtype: pd.DataFrame
	"""
	return mark_missing_values(load_products_with_suppliers(ensure_demo_db()))


def search_example(pages: int = 3) -> dict:
	"""Cost, offers and time of a live search, from the current scrape mode.

	:param pages: number of result pages read
	:type pages: int
	:return: figures of the Home example, per page and in total
	:rtype: dict
	"""
	mode = SCRAPE_MODES[DEFAULT_SCRAPE_MODE]
	seconds = mode.seconds_per_page * pages
	return {
		"pages": pages,
		"credits": mode.credits_per_page * pages,
		"credits_per_page": mode.credits_per_page,
		"offers": mode.products_per_page * pages,
		"offers_per_page": mode.products_per_page,
		"seconds_per_page": mode.seconds_per_page,
		"duration": f"{seconds} s" if seconds < 60 else f"{round(seconds / 60)} min",
	}


@lru_cache(maxsize=1)
def home_demo() -> dict:
	"""Build the Home demo once per process.

	:return: offers and states, see ``build_home_demo``
	:rtype: dict
	"""
	return build_home_demo(_load_demo_df())


def warm_home_demo() -> dict | None:
	"""Build the Home demo, or return ``None`` if the example cannot be built.

	:return: demo data, ``None`` on failure (the failure is logged)
	:rtype: dict | None
	"""
	try:
		return home_demo()
	except Exception:  # noqa: BLE001
		logger.exception("Could not build the Home demo")
		return None


@router.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
	demo = warm_home_demo()
	return render(
		request,
		"home.html",
		nav_active="home",
		demo=demo,
		view=demo and demo_view(demo, DEMO_START),
		slider={"min": DEMO_MIN, "max": DEMO_MAX, "ticks": DEMO_TICKS},
		search=search_example(),
	)


@router.get("/help", response_class=HTMLResponse)
def help_page(request: Request) -> HTMLResponse:
	return render(request, "help.html", nav_active="help", modes=mode_summaries())


@router.get("/world.json")
def world_json() -> JSONResponse:
	return JSONResponse(load_world_geojson(), headers={"Cache-Control": "public, max-age=86400"})
