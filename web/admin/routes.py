"""Owner-only admin views: Overview, Visits, Features (with funnels) and Incidents & log.

Every page reads the analytics database through one read-only connection per
request. A missing or broken database never gives a 500: each block falls back
to its empty state and the status line says the figures are missing, not zero.
"""

import sqlite3
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from loguru import logger

from web.admin import display
from web.admin.auth import AdminRoute, admin_enabled, require_admin
from web.analytics import queries
from web.analytics.events import FEATURES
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
JOURNAL_ROWS = 200
# Incident filters: anything else in the query string is ignored (no filter).
SEVERITY_FILTERS: tuple[tuple[str, str], ...] = (
	("", "Errors & warnings"),
	("error", "Errors"),
	("warning", "Warnings"),
	("info", "Info"),
)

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


def _render_view(
	request: Request,
	view: str,
	template: str,
	period: str,
	now: float,
	keep: dict[str, str] | None = None,
	**context: Any,
) -> HTMLResponse:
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
	:param keep: validated view parameters (filters, open funnel) the period and refresh links keep
	:type keep: dict[str, str] | None
	:param context: view-specific template variables
	:type context: Any
	:return: rendered page (never tracked)
	:rtype: HTMLResponse
	"""
	tz = queries.admin_timezone()
	path = next(p for key, p, _label in VIEWS if key == view)
	keep = {key: value for key, value in (keep or {}).items() if value}
	views = [
		{"href": f"{p}?period={period}", "label": label, "current": key == view} for key, p, label in VIEWS
	]
	periods = [
		{
			"href": f"{path}?{urlencode({'period': key, **keep})}",
			"label": display.PERIOD_LABELS[key],
			"current": key == period,
		}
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
		refresh_href=f"{path}?{urlencode({'period': period, **keep})}",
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


def _features(rows: list[dict], keep_dropped: bool = False) -> list[dict]:
	"""Features used in the period, most used first, with a time meter.

	:param rows: ``queries.features_table`` rows
	:type rows: list[dict]
	:param keep_dropped: also keep a feature used in the previous period only (it then shows ``▼ 100 %``)
	:type keep_dropped: bool
	:return: dicts ``feature``, ``label``, ``visitors``, ``avg``, ``meter`` (0-100, ``None`` without a time),
		``abandon``, ``abandon_bad``, ``change`` (``display.change`` of the visitors)
	:rtype: list[dict]
	"""
	used = sorted(
		(r for r in rows if r["visitors"] or (keep_dropped and r["visitors_prev"])),
		key=lambda r: (-r["visitors"], -r["visitors_prev"]),
	)
	longest = max((r["avg_ms"] or 0 for r in used), default=0)
	return [
		{
			"feature": r["feature"],
			"change": display.change(r["visitors"], r["visitors_prev"]),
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


def _feature_links(features: list[dict], period: str) -> list[dict]:
	"""Add to each feature row the page link (no JS) and the HTMX link of its funnel.

	:param features: ``_features`` rows
	:type features: list[dict]
	:param period: normalized period key
	:type period: str
	:return: the same rows with ``href`` and ``hx``
	:rtype: list[dict]
	"""
	for row in features:
		row["href"] = f"/admin/features?{urlencode({'period': period, 'feature': row['feature']})}#funnel-panel"
		row["hx"] = f"/admin/features/funnel?{urlencode({'feature': row['feature'], 'period': period})}"
	return features


def _funnel(reader: _Reader, feature: str, period: str, now: float, table: list[dict] | None = None) -> dict:
	"""Funnel of one feature: raw step counts with their true conversion from the step before, failures apart.

	:param reader: query runner
	:type reader: _Reader
	:param feature: key of ``FEATURES`` (already validated)
	:type feature: str
	:param period: normalized period key
	:type period: str
	:param now: current instant
	:type now: float
	:param table: ``queries.features_table`` rows when already read, to avoid a second read
	:type table: list[dict] | None
	:return: dict ``feature``, ``label``, ``steps`` (``label``, ``count``, ``width``, ``rate``), ``failures``
		(``label``, ``count``), ``drop`` (biggest step-to-step loss or ``None``), ``visitors``, ``change``,
		``has_data``
	:rtype: dict
	"""
	counts = reader.get(queries.funnel_conversion, [], period, now, feature)
	failed = reader.get(queries.funnel_failures, [], period, now, feature)
	if table is None:
		table = reader.get(queries.features_table, [], period, now)
	row = next((r for r in table if r["feature"] == feature), None)
	widest = max((n for _step, n, _kept in counts), default=0)
	steps = []
	for index, (step, count, kept) in enumerate(counts):
		# True conversion: visits of the step before that also reached this one (never above 100 %).
		previous = counts[index - 1][1] if index else None
		ratio = kept / previous if previous and kept is not None else None
		steps.append(
			{
				"label": display.step_label(feature, step),
				"count": count,
				"width": round(count * 100 / widest) if widest else 0,
				"rate": None if previous is None else display.format_percent(ratio),
				"ratio": ratio,
			}
		)
	losses = [(s["ratio"], i) for i, s in enumerate(steps) if s["ratio"] is not None and s["ratio"] < 1]
	drop = None
	if losses:
		ratio, index = min(losses)
		drop = {"before": steps[index - 1]["label"], "after": steps[index]["label"], "kept": display.format_percent(ratio)}
	return {
		"feature": feature,
		"label": display.FEATURE_LABELS.get(feature, feature),
		"steps": steps,
		"failures": [{"label": display.step_label(feature, step), "count": n} for step, n in failed],
		"drop": drop,
		"visitors": row["visitors"] if row else 0,
		"change": display.change(row["visitors"], row["visitors_prev"]) if row else None,
		"has_data": any(n for _step, n, _kept in counts) or any(n for _step, n in failed),
	}


@router.get("/admin/features", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def features_page(request: Request, period: str | None = None, feature: str | None = None) -> HTMLResponse:
	"""Features: every feature with data (visitors, average time, abandon, change) and one funnel open.

	Without JavaScript, a row links back to this page with ``feature`` set; with it, HTMX loads the funnel
	from ``/admin/features/funnel``. An unknown ``feature`` is ignored (the most used one is opened).

	:param request: current request
	:type request: Request
	:param period: ``24h``, ``7d``, ``30d`` or ``90d`` (anything else = ``7d``)
	:type period: str | None
	:param feature: key of ``FEATURES`` whose funnel is open
	:type feature: str | None
	:return: rendered page
	:rtype: HTMLResponse
	"""
	period = queries.normalize_period(period)
	requested = feature if feature in FEATURES else None
	now = _now()
	reader = _Reader(get_analytics().connect_readonly())
	try:
		table = reader.get(queries.features_table, [], period, now)
		features = _feature_links(_features(table, keep_dropped=True), period)
		open_feature = requested or (features[0]["feature"] if features else None)
		funnel = _funnel(reader, open_feature, period, now, table) if open_feature else None
	finally:
		if reader.conn is not None:
			reader.conn.close()
	return _render_view(
		request,
		"features",
		"admin_features.html",
		period,
		now,
		keep={"feature": requested or ""},
		db_ok=reader.ok,
		features=features,
		open_feature=open_feature,
		funnel=funnel,
	)


@router.get("/admin/features/funnel", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def funnel_fragment(request: Request, feature: str | None = None, period: str | None = None) -> Response:
	"""HTMX fragment: the funnel of one feature. ``feature`` is checked against ``FEATURES`` before any query.

	:param request: current request
	:type request: Request
	:param feature: key of ``FEATURES``
	:type feature: str | None
	:param period: ``24h``, ``7d``, ``30d`` or ``90d`` (anything else = ``7d``)
	:type period: str | None
	:return: ``_admin_funnel.html``, or a plain 404 (with the admin headers) for an unknown feature
	:rtype: Response
	"""
	if feature not in FEATURES:
		return PlainTextResponse("Not Found", status_code=404)
	period = queries.normalize_period(period)
	now = _now()
	reader = _Reader(get_analytics().connect_readonly())
	try:
		funnel = _funnel(reader, feature, period, now)
	finally:
		if reader.conn is not None:
			reader.conn.close()
	return render(
		request,
		"_admin_funnel.html",
		no_tracking=True,
		db_ok=reader.ok,
		funnel=funnel,
		period_label=display.PERIOD_LABELS[period],
		unavailable=display.UNAVAILABLE,
	)


def _incidents_href(period: str, severity: str | None, kind: str | None) -> str:
	"""Link to the Incidents view with the given filters (empty ones left out).

	:param period: normalized period key
	:type period: str
	:param severity: validated severity filter, or ``None``
	:type severity: str | None
	:param kind: validated kind filter, or ``None``
	:type kind: str | None
	:return: relative URL
	:rtype: str
	"""
	params = {"period": period, "severity": severity or "", "kind": kind or ""}
	return f"/admin/incidents?{urlencode({k: v for k, v in params.items() if v})}"


def _groups(groups: list[dict], tz: ZoneInfo) -> list[dict]:
	"""Incident groups, ready to show in the table.

	:param groups: ``queries.incident_groups`` rows
	:type groups: list[dict]
	:param tz: owner's zone
	:type tz: ZoneInfo
	:return: dicts ``title``, ``target``, ``message``, ``severity``, ``severity_label``, ``count``, ``first``,
		``last``, ``open``
	:rtype: list[dict]
	"""
	return [
		{
			"title": display.kind_label(g["kind"]),
			"target": g["target"] or "",
			"message": g["message"] or "",
			"severity": g["severity"],
			"severity_label": display.SEVERITY_LABELS.get(g["severity"], g["severity"]),
			"count": g["count"],
			"first": display.format_time(g["first"], tz),
			"last": display.format_time(g["last"], tz),
			"open": g["open"],
		}
		for g in groups
	]


def _journal(rows: list[dict], tz: ZoneInfo) -> list[dict]:
	"""Raw journal rows, formatted in the owner's zone.

	:param rows: ``queries.journal`` rows, newest first
	:type rows: list[dict]
	:param tz: owner's zone
	:type tz: ZoneInfo
	:return: dicts ``time``, ``severity``, ``severity_label``, ``kind``, ``target``, ``message``
	:rtype: list[dict]
	"""
	return [
		{
			"time": display.format_time(r["at"], tz),
			"severity": r["severity"],
			"severity_label": display.SEVERITY_LABELS.get(r["severity"], r["severity"]),
			"kind": display.kind_label(r["kind"]),
			"target": r["target"] or "",
			"message": r["message"] or "",
		}
		for r in rows
	]


@router.get("/admin/incidents", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def incidents_page(
	request: Request, period: str | None = None, severity: str | None = None, kind: str | None = None
) -> HTMLResponse:
	"""Incidents & log: incident groups (filterable by severity and kind), then the raw journal.

	``severity`` must be ``error``, ``warning`` or ``info`` and ``kind`` a key of ``display.KIND_LABELS``
	(the fixed list of kinds the site records); any other value is ignored. Without a severity, errors and
	warnings are shown.

	:param request: current request
	:type request: Request
	:param period: ``24h``, ``7d``, ``30d`` or ``90d`` (anything else = ``7d``)
	:type period: str | None
	:param severity: severity filter
	:type severity: str | None
	:param kind: incident kind filter
	:type kind: str | None
	:return: rendered page
	:rtype: HTMLResponse
	"""
	period = queries.normalize_period(period)
	severity = severity if severity in display.SEVERITY_LABELS else None
	kind = kind if kind in display.KIND_LABELS else None
	now = _now()
	tz = queries.admin_timezone()
	reader = _Reader(get_analytics().connect_readonly())
	try:
		groups = _groups(reader.get(queries.incident_groups, [], period, now, severity, kind), tz)
		journal = _journal(reader.get(queries.journal, [], JOURNAL_ROWS), tz)
	finally:
		if reader.conn is not None:
			reader.conn.close()
	severity_filters = [
		{"href": _incidents_href(period, value or None, kind), "label": label, "current": (value or None) == severity}
		for value, label in SEVERITY_FILTERS
	]
	kind_filters = [{"href": _incidents_href(period, severity, None), "label": "All kinds", "current": kind is None}]
	kind_filters += [
		{"href": _incidents_href(period, severity, key), "label": label, "current": key == kind}
		for key, label in display.KIND_LABELS.items()
	]
	return _render_view(
		request,
		"incidents",
		"admin_incidents.html",
		period,
		now,
		keep={"severity": severity or "", "kind": kind or ""},
		db_ok=reader.ok,
		filtered=severity is not None or kind is not None,
		severity_filtered=severity is not None,
		severity_filters=severity_filters,
		kind_filters=kind_filters,
		groups=groups,
		journal=journal,
		journal_rows=JOURNAL_ROWS,
		tz_name=tz.key,
	)
