"""Presentation helpers for the admin pages: owner-zone times, durations, changes, ECharts options.

Everything here is pure (no database, no request): the routes pass the query
results in and get ready-to-render values back.
"""

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

PERIOD_LABELS = {"24h": "24 hours", "7d": "7 days", "30d": "30 days", "90d": "90 days"}

SEVERITY_COLORS = {"error": "#b91c1c", "warning": "#b45309", "info": "#485370"}
SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}

KIND_LABELS = {
	"nl_failed": "Questions failing",
	"search_blocked": "Search blocked",
	"search_failed": "Search failed",
	"key_refused": "Key refused",
	"server_error": "Server error",
	"rate_limited": "Limit reached",
	"app_started": "Deploy",
}

FEATURE_LABELS = {
	"home_demo": "Home demo",
	"explore_filters": "Explore filters",
	"best_picks": "Best picks cards",
	"nl_question": "Questions in plain English",
	"csv_export": "CSV export",
	"search": "Live search",
	"key": "ScrapingBee key",
	"help": "Help page",
}

# What a visit did at each step of a funnel, keyed by (feature, step) of ``web.analytics.events.FEATURES``.
STEP_LABELS = {
	("home_demo", "shown"): "Saw the demo",
	("home_demo", "changed"): "Moved the quantity",
	("explore_filters", "changed"): "Changed a filter",
	("explore_filters", "cards_shown"): "Saw the matching cards",
	("best_picks", "shown"): "Saw the best picks",
	("best_picks", "opened"): "Opened a pick",
	("nl_question", "opened"): "Opened the question box",
	("nl_question", "asked"): "Asked a question",
	("nl_question", "answered"): "Got an answer",
	("nl_question", "chart_shown"): "Saw the chart",
	("csv_export", "clicked"): "Exported a CSV",
	("search", "opened"): "Opened the page",
	("search", "estimated"): "Saw the cost estimate",
	("search", "started"): "Started a search",
	("search", "first_page"): "Got the first page",
	("search", "done"): "Search finished",
	("search", "blocked"): "Blocked by the marketplace",
	("key", "form_opened"): "Opened the key form",
	("key", "added"): "Added a key",
	("key", "refused"): "Key refused",
	("help", "opened"): "Opened the page",
}

SEVERITY_LABELS = {"error": "Error", "warning": "Warning", "info": "Info"}

PAGE_LABELS = {"/": "/ (home)"}

DEVICE_LABELS = {"desktop": "Desktop", "mobile": "Mobile", "tablet": "Tablet"}

UNAVAILABLE = "Unavailable: the analytics database could not be read."

REFERRER_LABELS = {
	"google": "Google",
	"linkedin": "LinkedIn",
	"github": "GitHub",
	"direct": "Direct",
	"other": "Other sites",
}

_ACCENT = "#15296b"
_AXIS = "#94a3b8"
_GRID_LINE = "#eef2f6"


def kind_label(kind: str) -> str:
	"""Readable name of an incident kind (the raw kind when unknown).

	:param kind: incident kind, e.g. ``nl_failed``
	:type kind: str
	:return: label shown to the owner
	:rtype: str
	"""
	return KIND_LABELS.get(kind, kind)


def step_label(feature: str, step: str) -> str:
	"""Readable name of a funnel step (the raw step when unknown).

	:param feature: feature key, e.g. ``nl_question``
	:type feature: str
	:param step: step key, e.g. ``asked``
	:type step: str
	:return: label shown to the owner
	:rtype: str
	"""
	return STEP_LABELS.get((feature, step), step)


def format_time(ts: float, tz: ZoneInfo) -> str:
	"""Format an instant in the owner's zone, like ``Dec 30, 14:05``.

	Month names are fixed English (no locale dependency).

	:param ts: Unix seconds (UTC)
	:type ts: float
	:param tz: owner's zone (``ADMIN_TIMEZONE``)
	:type tz: ZoneInfo
	:return: formatted local time
	:rtype: str
	"""
	local = datetime.fromtimestamp(ts, tz)
	return f"{MONTHS[local.month - 1]} {local.day}, {local:%H:%M}"


def format_day(day: date) -> str:
	"""Format a local day, like ``Dec 30``.

	:param day: local calendar day
	:type day: date
	:return: formatted day
	:rtype: str
	"""
	return f"{MONTHS[day.month - 1]} {day.day}"


def format_duration(ms: float | int | None) -> str:
	"""Readable duration: ``45 s``, ``2 min 05 s``, ``1 h 05 min``; ``< 1 s`` below a second.

	:param ms: duration in milliseconds (medians may be floats)
	:type ms: float | int | None
	:return: formatted duration, ``—`` when unknown
	:rtype: str
	"""
	if ms is None:
		return "—"
	if ms <= 0:
		return "0 s"
	if ms < 1000:
		return "< 1 s"
	seconds = int(round(ms / 1000))
	if seconds < 60:
		return f"{seconds} s"
	minutes, seconds = divmod(seconds, 60)
	if minutes < 60:
		return f"{minutes} min {seconds:02d} s"
	hours, minutes = divmod(minutes, 60)
	return f"{hours} h {minutes:02d} min"


def format_percent(ratio: float | None) -> str:
	"""Format a 0..1 ratio as ``12 %`` (``—`` when unknown).

	:param ratio: ratio between 0 and 1
	:type ratio: float | None
	:return: formatted percentage
	:rtype: str
	"""
	if ratio is None:
		return "—"
	return f"{round(ratio * 100)} %"


def change(current: float | None, previous: float | None) -> dict | None:
	"""Change of a figure against the previous period, ready to show.

	Never ``0 %`` nor ``NaN``: equal values read ``same``, a tiny change
	``▲ <1 %``, a figure absent before and present now ``new``, and nothing at
	all when both periods are empty.

	:param current: value of the current period (``None`` = no data)
	:type current: float | None
	:param previous: value of the previous period (``None`` = no data)
	:type previous: float | None
	:return: ``{"text", "direction"}`` (direction ``up``/``down``/``flat``), or ``None``
	:rtype: dict | None
	"""
	current = current or 0
	previous = previous or 0
	if not current and not previous:
		return None
	if not previous:
		return {"text": "new", "direction": "up"}
	if current == previous:
		return {"text": "same", "direction": "flat"}
	ratio = (current - previous) / previous
	arrow, direction = ("▲", "up") if ratio > 0 else ("▼", "down")
	percent = round(abs(ratio) * 100)
	return {"text": f"{arrow} {percent} %" if percent else f"{arrow} <1 %", "direction": direction}


def shares(rows: list[tuple[str, int]], labels: dict[str, str] | None = None) -> list[dict]:
	"""Rows with their share of the total, for the ranked lists.

	:param rows: (value, count), descending
	:type rows: list[tuple[str, int]]
	:param labels: optional readable names for the values
	:type labels: dict[str, str] | None
	:return: dicts ``label``, ``count``, ``percent`` (int, for the bar) and ``share`` (text, ``<1 %`` rather
		than ``0 %``); empty when the total is 0
	:rtype: list[dict]
	"""
	total = sum(count for _value, count in rows)
	if not total:
		return []
	labels = labels or {}
	items = []
	for value, count in rows:
		percent = round(count * 100 / total)
		items.append(
			{
				"label": labels.get(value, value or "unknown"),
				"count": count,
				"percent": max(percent, 1) if count else 0,
				"share": f"{percent} %" if percent or not count else "<1 %",
			}
		)
	return items


def _bucket_key(bucket: Any) -> Any:
	"""Identity of a timeline bucket: the instant for hourly datetimes, the day otherwise.

	Aware datetimes on both sides of a DST fold compare equal, so hourly
	buckets are told apart by their timestamp, never by the label.

	:param bucket: ``date`` or aware ``datetime``
	:type bucket: Any
	:return: hashable identity
	:rtype: Any
	"""
	return bucket.timestamp() if isinstance(bucket, datetime) else bucket


def axis_labels(buckets: list[Any]) -> list[str]:
	"""X axis labels, all distinct: ``Dec 30`` for days; ``14:00`` for hours.

	The first hour and each midnight carry their day (``Dec 29, 15:00``), so the
	two ends of a 24 h window never share a label; the hour repeated by a DST
	fall-back carries its zone abbreviation (``01:00 EST``).

	:param buckets: ``date`` or aware ``datetime`` values, in order
	:type buckets: list[Any]
	:return: labels in the same order
	:rtype: list[str]
	"""
	labels: list[str] = []
	for index, bucket in enumerate(buckets):
		if isinstance(bucket, datetime):
			label = f"{bucket:%H}:00"
			if index == 0 or bucket.hour == 0:
				label = f"{format_day(bucket.date())}, {label}"
			if label in labels:
				label = f"{label} {bucket.tzname()}"
		else:
			label = format_day(bucket)
		labels.append(label)
	return labels


def incident_marks(buckets: list[Any], timeline: list[dict]) -> list[dict]:
	"""One ECharts ``markLine`` entry per bucket with incidents, coloured by its worst severity.

	:param buckets: chart buckets, in order (same type as the timeline's ``day``)
	:type buckets: list[Any]
	:param timeline: ``queries.incidents_timeline`` rows
	:type timeline: list[dict]
	:return: markLine data entries (``xAxis`` = bucket index)
	:rtype: list[dict]
	"""
	index = {_bucket_key(bucket): i for i, bucket in enumerate(buckets)}
	grouped: dict[int, list[dict]] = {}
	for row in timeline:
		position = index.get(_bucket_key(row["day"]))
		if position is not None:
			grouped.setdefault(position, []).append(row)
	marks = []
	for position in sorted(grouped):
		rows = sorted(grouped[position], key=lambda r: (SEVERITY_RANK.get(r["severity"], 3), -r["count"]))
		worst = rows[0]
		text = kind_label(worst["kind"])
		if worst["count"] > 1:
			text += f" ×{worst['count']}"
		if len(rows) > 1:
			text += f" +{len(rows) - 1}"
		color = SEVERITY_COLORS.get(worst["severity"], SEVERITY_COLORS["info"])
		marks.append(
			{
				"xAxis": position,
				"lineStyle": {"color": color, "type": "dashed", "width": 1.5},
				"label": {"formatter": text, "color": color, "position": "insideEndTop", "fontSize": 11},
			}
		)
	return marks


def visits_chart_option(series: list[tuple[Any, int]], timeline: list[dict]) -> dict:
	"""ECharts option of the visits line, with incidents as dashed vertical markers.

	:param series: ``queries.visits_per_day`` rows (bucket, visits)
	:type series: list[tuple[Any, int]]
	:param timeline: ``queries.incidents_timeline`` rows
	:type timeline: list[dict]
	:return: ECharts option (to pass through ``chart_context``)
	:rtype: dict
	"""
	buckets = [bucket for bucket, _count in series]
	return {
		"animation": False,
		"grid": {"containLabel": True, "top": 28, "right": 28, "bottom": 4, "left": 4},
		"tooltip": {"trigger": "axis"},
		"xAxis": {
			"type": "category",
			"boundaryGap": False,
			"data": axis_labels(buckets),
			"axisLine": {"lineStyle": {"color": "#d3dae8"}},
			"axisTick": {"show": False},
			"axisLabel": {"color": "#485370", "alignMinLabel": "left", "alignMaxLabel": "right"},
		},
		"yAxis": {
			"type": "value",
			"minInterval": 1,
			"axisLabel": {"color": _AXIS, "fontFamily": "Inter"},
			"splitLine": {"lineStyle": {"color": _GRID_LINE}},
		},
		"series": [
			{
				"name": "Visits",
				"type": "line",
				"data": [count for _bucket, count in series],
				"smooth": False,
				"symbol": "circle",
				"symbolSize": 6,
				"lineStyle": {"width": 2.5, "color": _ACCENT},
				"itemStyle": {"color": _ACCENT},
				"areaStyle": {"color": "#e6ebf8"},
				"markLine": {"symbol": ["none", "none"], "silent": True, "data": incident_marks(buckets, timeline)},
			}
		],
	}


def durations_chart_option(rows: list[tuple[str, int]]) -> dict:
	"""ECharts option of the visit duration distribution (bars).

	:param rows: ``queries.visit_durations`` rows (bucket label, visits)
	:type rows: list[tuple[str, int]]
	:return: ECharts option (to pass through ``chart_context``)
	:rtype: dict
	"""
	return {
		"animation": False,
		"grid": {"containLabel": True, "top": 16, "right": 8, "bottom": 4, "left": 4},
		"tooltip": {"trigger": "axis"},
		"xAxis": {
			"type": "category",
			"data": [label for label, _count in rows],
			"axisLine": {"lineStyle": {"color": "#d3dae8"}},
			"axisTick": {"show": False},
			"axisLabel": {"color": "#485370", "interval": 0, "fontSize": 11},
		},
		"yAxis": {
			"type": "value",
			"minInterval": 1,
			"axisLabel": {"color": _AXIS, "fontFamily": "Inter"},
			"splitLine": {"lineStyle": {"color": _GRID_LINE}},
		},
		"series": [
			{
				"name": "Visits",
				"type": "bar",
				"data": [count for _label, count in rows],
				"barMaxWidth": 44,
				"itemStyle": {"color": "#4a66b8", "borderRadius": [3, 3, 0, 0]},
				"label": {"show": True, "position": "top", "color": "#0d1836", "fontFamily": "Inter"},
			}
		],
	}
