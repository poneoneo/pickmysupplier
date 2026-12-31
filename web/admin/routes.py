"""Owner-only admin views: Overview (``/admin``) and Visits (``/admin/visits``).

Every page reads the analytics database through one read-only connection per
request. A missing or broken database never gives a 500: each block falls back
to its empty state and the status line says the figures are missing, not zero.
"""

import sqlite3
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from loguru import logger

from web.admin import display
from web.admin.auth import AdminRoute, admin_enabled, require_admin
from web.analytics import queries
from web.analytics.service import get_analytics
from web.charts import chart_context
from web.rendering import render

__all__ = ["VIEWS", "router"]

# (key, path, label) of the four admin views, in the order of the top bar.
VIEWS: tuple[tuple[str, str, str], ...] = (
	("overview", "/admin", "Overview"),
	("visits", "/admin/visits", "Visits"),
	("features", "/admin/features", "Features"),
	("incidents", "/admin/incidents", "Incidents & log"),
)
RECENT_INCIDENTS = 6
TOP_PAGES = 6
LAST_VISITS = 50
SLOW_ABANDON = 0.3

_now: Callable[[], float] = time.time

router = APIRouter(route_class=AdminRoute, dependencies=[Depends(admin_enabled)])


class _Reader:
	"""Runs dashboard queries on one connection; a failed query gives its default and marks the read as partial."""

	def __init__(self, conn: sqlite3.Connection | None) -> None:
		"""Wrap the connection of one request.

		:param conn: read-only connection, or ``None`` when the database could not be opened
		:type conn: sqlite3.Connection | None
		"""
		self.conn = conn
		self.ok = conn is not None

	def get(self, query: Callable, default: Any, *args: Any) -> Any:
		"""Run ``query(conn, *args)``, or return ``default`` when the database is unreadable.

		:param query: function of ``web.analytics.queries``
		:type query: Callable
		:param default: value used when the query cannot run
		:type default: Any
		:param args: query arguments after the connection
		:type args: Any
		:return: the query result or ``default``
		:rtype: Any
		"""
		if self.conn is None:
			return default
		try:
			return query(self.conn, *args)
		except sqlite3.Error as error:
			self.ok = False
			logger.warning("Admin query {} failed: {}", getattr(query, "__name__", "query"), type(error).__name__)
			return default


def _range_label(period: str, now: float, tz: ZoneInfo) -> str:
	"""Dates covered by the period in the owner's zone, like ``Dec 23 – Dec 30``.

	:param period: normalized period key
	:type period: str
	:param now: current instant (Unix seconds)
	:type now: float
	:param tz: owner's zone
	:type tz: ZoneInfo
	:return: readable range
	:rtype: str
	"""
	start = now - queries.PERIODS[period] * 86400
	if period == "24h":
		return f"{display.format_time(start, tz)} – {display.format_time(now, tz)}"
	first = datetime.fromtimestamp(start, tz).date()
	last = datetime.fromtimestamp(now, tz).date()
	return f"{display.format_day(first)} – {display.format_day(last)}"


def _render_view(request: Request, view: str, template: str, period: str, now: float, **context: Any) -> HTMLResponse:
	"""Render an admin view with the shared top bar context.

	:param request: current request
	:type request: Request
	:param view: key of the current view in ``VIEWS``
	:type view: str
	:param template: template file name
	:type template: str
	:param period: normalized period key
	:type period: str
	:param now: instant the figures were computed at
	:type now: float
	:param context: view-specific template variables
	:type context: Any
	:return: rendered page (never tracked)
	:rtype: HTMLResponse
	"""
	tz = queries.admin_timezone()
	path = next(p for key, p, _label in VIEWS if key == view)
	views = [
		{"href": f"{p}?period={period}", "label": label, "current": key == view} for key, p, label in VIEWS
	]
	periods = [
		{"href": f"{path}?period={key}", "label": display.PERIOD_LABELS[key], "current": key == period}
		for key in queries.PERIODS
	]
	return render(
		request,
		template,
		no_tracking=True,
		views=views,
		periods=periods,
		period=period,
		period_label=display.PERIOD_LABELS[period],
		range_label=_range_label(period, now, tz),
		refresh_href=f"{path}?period={period}",
		heading=next(label for key, _p, label in VIEWS if key == view),
		unavailable=display.UNAVAILABLE,
		**context,
	)


def _top_shares(rows: list[tuple[str, int]]) -> list[dict]:
	"""The ``TOP_PAGES`` most viewed pages, each with its share of **all** page views.

	:param rows: ``queries.top_pages`` rows, descending
	:type rows: list[tuple[str, int]]
	:return: ``display.shares`` items, at most ``TOP_PAGES``
	:rtype: list[dict]
	"""
	return display.shares(rows, display.PAGE_LABELS)[:TOP_PAGES]


def _visits_chart(reader: _Reader, period: str, now: float, tz: ZoneInfo) -> dict | None:
	"""Context of the visits-per-day chart with incident markers, ``None`` when there is nothing to draw.

	:param reader: query runner
	:type reader: _Reader
	:param period: normalized period key
	:type period: str
	:param now: current instant
	:type now: float
	:param tz: owner's zone
	:type tz: ZoneInfo
	:return: ``chart_context`` result, or ``None`` (no visit and no incident in the period)
	:rtype: dict | None
	"""
	series = reader.get(queries.visits_per_day, [], period, now, tz)
	timeline = reader.get(queries.incidents_timeline, [], period, now, tz)
	if not series or not (sum(count for _bucket, count in series) or timeline):
		return None
	return chart_context(display.visits_chart_option(series, timeline), height=300)


def _status(reader: _Reader, overview: dict | None, tz: ZoneInfo) -> dict:
	"""Status line: open alert, all clear, or unreadable data.

	:param reader: query runner (its ``ok`` flag is read)
	:type reader: _Reader
	:param overview: ``queries.overview`` result, ``None`` when unavailable
	:type overview: dict | None
	:param tz: owner's zone
	:type tz: ZoneInfo
	:return: dict ``level`` (``error``/``warning``/``ok``/``unknown``) and ``text``
	:rtype: dict
	"""
	if overview is None or not reader.ok:
		return {
			"level": "unknown",
			"text": f"{display.UNAVAILABLE} The figures below are missing, not zero.",
		}
	alert = overview.get("status")
	if alert is None:
		return {"level": "ok", "text": "No error or warning in the last 24 hours."}
	word = "error" if alert["severity"] == "error" else "warning"
	return {
		"level": alert["severity"],
		"text": (
			f"Open {word}: {display.kind_label(alert['kind'])} ({alert['target']}), "
			f"last seen {display.format_time(alert['at'], tz)}."
		),
	}


def _readings(overview: dict | None) -> list[dict]:
	"""The four overview figures with their change against the previous period.

	:param overview: ``queries.overview`` result, ``None`` when unavailable
	:type overview: dict | None
	:return: dicts ``label``, ``value``, ``change``, ``note``, ``note_bad`` (empty when unavailable)
	:rtype: list[dict]
	"""
	if overview is None:
		return []
	median = overview["median_visit_ms"]
	median_prev = overview["median_visit_ms_prev"]
	started, blocked = overview["searches_started"], overview["searches_blocked"]
	asked, unanswered = overview["questions_asked"], overview["questions_unanswered"]
	return [
		{
			"label": "Visits",
			"value": str(overview["visits"]),
			"change": display.change(overview["visits"], overview["visits_prev"]),
			"note": "",
			"note_bad": False,
		},
		{
			"label": "Median visit",
			"value": display.format_duration(median),
			"change": None if median is None else display.change(median, median_prev),
			"note": "No visits yet" if median is None else "visible time",
			"note_bad": False,
		},
		{
			"label": "Searches started",
			"value": str(started),
			"change": display.change(started, overview["searches_started_prev"]),
			"note": f"{blocked} blocked" if started or blocked else "",
			"note_bad": blocked > 0,
		},
		{
			"label": "Questions asked",
			"value": str(asked),
			"change": display.change(asked, overview["questions_asked_prev"]),
			"note": f"{unanswered} unanswered" if asked or unanswered else "",
			"note_bad": unanswered > 0,
		},
	]


def _incidents(groups: list[dict], tz: ZoneInfo) -> list[dict]:
	"""Recent incident groups, ready to list.

	:param groups: ``queries.incident_groups`` rows (open first, then most recent)
	:type groups: list[dict]
	:param tz: owner's zone
	:type tz: ZoneInfo
	:return: dicts ``title``, ``detail``, ``when``, ``severity``, ``open``
	:rtype: list[dict]
	"""
	items = []
	for group in groups[:RECENT_INCIDENTS]:
		title = display.kind_label(group["kind"])
		if group["count"] > 1:
			title += f" ×{group['count']}"
		detail = group["target"] or ""
		if group["message"]:
			detail = f"{detail} · {group['message']}" if detail else group["message"]
		items.append(
			{
				"title": title,
				"detail": detail,
				"when": display.format_time(group["last"], tz),
				"severity": group["severity"],
				"open": group["open"],
			}
		)
	return items


def _features(rows: list[dict]) -> list[dict]:
	"""Features used in the period, most used first, with a time meter.

	:param rows: ``queries.features_table`` rows
	:type rows: list[dict]
	:return: dicts ``label``, ``visitors``, ``avg``, ``meter`` (0-100, ``None`` without a time), ``abandon``,
		``abandon_bad``
	:rtype: list[dict]
	"""
	used = sorted((r for r in rows if r["visitors"]), key=lambda r: -r["visitors"])
	longest = max((r["avg_ms"] or 0 for r in used), default=0)
	return [
		{
			"label": display.FEATURE_LABELS.get(r["feature"], r["feature"]),
			"visitors": r["visitors"],
			"avg": display.format_duration(r["avg_ms"]),
			"meter": None if r["avg_ms"] is None else round(r["avg_ms"] * 100 / longest) if longest else 0,
			"abandon": display.format_percent(r["abandon_rate"]),
			"abandon_bad": (r["abandon_rate"] or 0) >= SLOW_ABANDON,
		}
		for r in used
	]


def _last_visits(rows: list[dict], tz: ZoneInfo) -> list[dict]:
	"""Last visits, formatted: time, landing page, device, referrer, pages, visible time (nothing else).

	:param rows: ``queries.recent_visits`` rows
	:type rows: list[dict]
	:param tz: owner's zone
	:type tz: ZoneInfo
	:return: display rows
	:rtype: list[dict]
	"""
	return [
		{
			"time": display.format_time(r["started"], tz),
			"landing": r["landing"],
			"device": display.DEVICE_LABELS.get(r["device"], r["device"]),
			"referrer": display.REFERRER_LABELS.get(r["referrer"], r["referrer"]),
			"pages": r["pages"],
			"visible": display.format_duration(r["visible_ms"]),
		}
		for r in rows
	]


@router.get("/admin", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def overview_page(request: Request, period: str | None = None) -> HTMLResponse:
	"""Overview: status, key figures, visits with incidents, recent incidents, time per feature, pages.

	:param request: current request
	:type request: Request
	:param period: ``24h``, ``7d``, ``30d`` or ``90d`` (anything else = ``7d``)
	:type period: str | None
	:return: rendered page
	:rtype: HTMLResponse
	"""
	period = queries.normalize_period(period)
	now = _now()
	tz = queries.admin_timezone()
	reader = _Reader(get_analytics().connect_readonly())
	try:
		overview = reader.get(queries.overview, None, period, now)
		visits_chart = _visits_chart(reader, period, now, tz)
		incidents = _incidents(reader.get(queries.incident_groups, [], period, now), tz)
		features = _features(reader.get(queries.features_table, [], period, now))
		pages = _top_shares(reader.get(queries.top_pages, [], period, now))
		referrers = display.shares(reader.get(queries.referrers, [], period, now), display.REFERRER_LABELS)
	finally:
		if reader.conn is not None:
			reader.conn.close()
	return _render_view(
		request,
		"overview",
		"admin_overview.html",
		period,
		now,
		db_ok=reader.ok,
		status=_status(reader, overview, tz),
		readings=_readings(overview),
		visits_chart=visits_chart,
		incidents=incidents,
		features=features,
		pages=pages,
		referrers=referrers,
	)


@router.get("/admin/visits", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def visits_page(request: Request, period: str | None = None) -> HTMLResponse:
	"""Visits: per day, duration distribution, landing pages, pages viewed, referrers, devices, last 50 visits.

	:param request: current request
	:type request: Request
	:param period: ``24h``, ``7d``, ``30d`` or ``90d`` (anything else = ``7d``)
	:type period: str | None
	:return: rendered page
	:rtype: HTMLResponse
	"""
	period = queries.normalize_period(period)
	now = _now()
	tz = queries.admin_timezone()
	reader = _Reader(get_analytics().connect_readonly())
	try:
		visits_chart = _visits_chart(reader, period, now, tz)
		durations = reader.get(queries.visit_durations, [], period, now)
		landing = display.shares(reader.get(queries.landing_pages, [], period, now), display.PAGE_LABELS)
		pages = display.shares(reader.get(queries.top_pages, [], period, now), display.PAGE_LABELS)
		referrers = display.shares(reader.get(queries.referrers, [], period, now), display.REFERRER_LABELS)
		devices = display.shares(reader.get(queries.devices, [], period, now), display.DEVICE_LABELS)
		last_visits = _last_visits(reader.get(queries.recent_visits, [], period, now, LAST_VISITS), tz)
	finally:
		if reader.conn is not None:
			reader.conn.close()
	return _render_view(
		request,
		"visits",
		"admin_visits.html",
		period,
		now,
		db_ok=reader.ok,
		visits_chart=visits_chart,
		durations_chart=chart_context(display.durations_chart_option(durations), height=240) if durations else None,
		landing=landing,
		pages=pages,
		referrers=referrers,
		devices=devices,
		last_visits=last_visits,
	)
