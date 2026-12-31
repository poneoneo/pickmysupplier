"""Page admin : vue d'ensemble et vue Visites (états vides, chiffres, période, graphiques)."""

import json
import re
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from web.admin import auth, display
from web.admin import routes as admin_routes
from web.admin.passwords import hash_password
from web.analytics import service
from web.analytics.notify import Notifier
from web.analytics.store import AnalyticsStore
from web.rate_limit import SlidingWindowLimiter

PASSWORD = "correct horse battery"
TORONTO = ZoneInfo("America/Toronto")
NOW = datetime(2026, 12, 30, 15, 0, tzinfo=TORONTO).timestamp()
DAY = 86400
CHART_DATA = re.compile(r'<script type="application/json" class="chart-data">(.*?)</script>', re.S)
IPV4 = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
IPV6 = re.compile(r"\b[0-9a-f]{1,4}(?::[0-9a-f]{0,4}){2,7}\b", re.I)


@pytest.fixture(scope="module")
def encoded() -> str:
	return hash_password(PASSWORD)


@pytest.fixture(autouse=True)
def setup(monkeypatch, encoded):
	"""Admin configured, fixed clock, owner zone = Toronto, fresh attempt counter."""
	monkeypatch.setenv("ADMIN_PASSWORD_HASH", encoded)
	monkeypatch.delenv("ADMIN_TIMEZONE", raising=False)
	monkeypatch.setattr(auth, "login_limiter", SlidingWindowLimiter(auth.LOGIN_ATTEMPTS, auth.LOGIN_WINDOW_SECONDS))
	monkeypatch.setattr(admin_routes, "_now", lambda: NOW)
	auth._well_formed.cache_clear()
	yield
	auth._well_formed.cache_clear()


@pytest.fixture
def store(tmp_path):
	"""Analytics on a temporary database the test fills directly."""
	analytics_store = AnalyticsStore(tmp_path / "admin-pages" / "analytics.sqlite")
	previous = service.get_analytics()
	service.set_analytics(service.Analytics(analytics_store, Notifier(topic=None)))
	yield analytics_store
	service.set_analytics(previous)
	analytics_store.close()


@pytest.fixture
def admin(client, store):
	"""A signed-in client."""
	response = client.post("/admin/login", data={"password": PASSWORD, "csrf_token": client.csrf}, follow_redirects=False)
	assert response.status_code == 303
	return client


def _v(n: int) -> str:
	return f"{n:032x}"


def _fill(store: AnalyticsStore) -> None:
	"""Five visits this week, two the week before, steps, page views and two incidents."""
	conn = store.connect()
	visits = [
		# (n, started, visible_ms, landing, referrer, device)
		(1, NOW - 2 * 3600, 5_000, "/", "linkedin", "desktop"),
		(2, NOW - DAY - 3600, 20_000, "/", "linkedin", "mobile"),
		(3, NOW - 2 * DAY, 65_000, "/explore", "linkedin", "desktop"),
		(4, NOW - 3 * DAY, 185_000, "/explore", "direct", "desktop"),
		(5, NOW - 4 * DAY, 900_000, "/", "direct", "desktop"),
		(8, NOW - 9 * DAY, 10_000, "/", "google", "desktop"),
		(9, NOW - 10 * DAY, 10_000, "/", "google", "desktop"),
	]
	for n, started, ms, landing, ref, dev in visits:
		conn.execute(
			"INSERT INTO visits (id, started, last_seen, landing, referrer, device, visible_ms) VALUES (?,?,?,?,?,?,?)",
			(_v(n), started, started, landing, ref, dev, ms),
		)
	for n, path in [(1, "/"), (1, "/explore"), (2, "/"), (2, "/explore"), (3, "/explore"), (4, "/explore"), (5, "/"), (5, "/search")]:
		started = next(v[1] for v in visits if v[0] == n)
		conn.execute("INSERT INTO page_views (visit_id, path, at, visible_ms) VALUES (?,?,?,0)", (_v(n), path, started + 5))
	steps = [
		(1, "search", "started"),
		(2, "search", "started"),
		(2, "search", "blocked"),
		(1, "nl_question", "opened"),
		(1, "nl_question", "asked"),
		(2, "nl_question", "asked"),
		(3, "nl_question", "asked"),
		(1, "nl_question", "answered"),
		(2, "nl_question", "answered"),
	]
	for n, feature, step in steps:
		started = next(v[1] for v in visits if v[0] == n)
		conn.execute(
			"INSERT INTO feature_events (visit_id, feature, step, at, ms) VALUES (?,?,?,?,NULL)",
			(_v(n), feature, step, started + 10),
		)
	for at, kind, severity, target, message in [
		(NOW - 3600, "nl_failed", "error", "nl_question", "A question failed (TimeoutError)"),
		(NOW - 2 * DAY, "search_blocked", "warning", "search_api", "The marketplace blocked a live search"),
		(NOW - 2 * DAY + 60, "search_blocked", "warning", "search_api", "The marketplace blocked a live search"),
	]:
		conn.execute(
			"INSERT INTO incidents (at, kind, severity, target, message, fingerprint) VALUES (?,?,?,?,?,?)",
			(at, kind, severity, target, message, f"{kind}:{target}"),
		)
	conn.commit()
	conn.close()


def _charts(html: str) -> list[dict]:
	return [json.loads(raw) for raw in CHART_DATA.findall(html)]


# --- Accès -----------------------------------------------------------------


@pytest.mark.parametrize("path", ["/admin", "/admin/visits", "/admin/visits?period=30d"])
def test_signed_out_is_redirected_to_login(client, store, path):
	response = client.get(path, follow_redirects=False)
	assert response.status_code == 303
	assert response.headers["location"] == "/admin/login"


def test_disabled_admin_is_404(client, store, monkeypatch):
	monkeypatch.delenv("ADMIN_PASSWORD_HASH")
	assert client.get("/admin/visits", follow_redirects=False).status_code == 404


@pytest.mark.parametrize("path", ["/admin", "/admin/visits"])
def test_pages_are_private_and_untracked(admin, path):
	response = admin.get(path)
	assert response.status_code == 200
	assert response.headers["cache-control"] == "no-store"
	assert response.headers["x-robots-tag"] == "noindex"
	assert '<meta name="robots" content="noindex">' in response.text
	assert "track.js" not in response.text
	unversioned = re.findall(r'(?:href|src)="(/static/[^"?]+)"', response.text)
	assert unversioned == []
	assert "admin.css?v=" in response.text


def test_logout_is_a_csrf_post_form(admin):
	html = admin.get("/admin").text
	form = re.search(r'<form[^>]*action="/admin/logout"[^>]*>.*?</form>', html, re.S).group(0)
	assert 'method="post"' in form
	assert f'value="{admin.csrf}"' in form
	assert "Log out" in form


# --- États vides -------------------------------------------------------------


@pytest.mark.parametrize("path", ["/admin", "/admin/visits"])
def test_empty_database_shows_empty_states_not_zero_percent(admin, path):
	html = admin.get(path).text
	assert "No visits in this period yet" in html
	assert "0 %" not in html
	assert "NaN" not in html
	assert "None" not in html
	assert "▲" not in html and "▼" not in html
	assert "chart-data" not in html, "an empty period draws no chart"


def test_empty_overview_never_reads_as_all_good_without_data(admin):
	html = admin.get("/admin").text
	assert "No error or warning in the last 24 hours" in html
	assert "No feature used in this period yet" in html
	assert "No errors or warnings in this period" in html


@pytest.mark.parametrize("path", ["/admin", "/admin/visits"])
def test_broken_database_renders_empty_states(client, store, tmp_path, path):
	response = client.post("/admin/login", data={"password": PASSWORD, "csrf_token": client.csrf}, follow_redirects=False)
	assert response.status_code == 303
	broken = tmp_path / "broken.sqlite"
	broken.write_bytes(b"this is not a database at all" * 100)
	service.set_analytics(service.Analytics(AnalyticsStore(broken), Notifier(topic=None)))
	response = client.get(path)
	assert response.status_code == 200
	html = response.text
	assert "could not be read" in html
	assert html.count("Unavailable: the analytics database could not be read.") >= 5, "every block says so"
	for empty in (
		"No visits in this period yet",
		"No errors or warnings in this period",
		"No feature used in this period yet",
		"No page views in this period yet",
		"No error or warning in the last 24 hours",
	):
		assert empty not in html, f"missing data must not read as zero or all good: {empty}"
	assert "0 %" not in html
	assert "chart-data" not in html


def test_admin_connection_is_read_only(store):
	conn = service.get_analytics().connect_readonly()
	try:
		with pytest.raises(sqlite3.OperationalError, match="readonly"):
			conn.execute("INSERT INTO incidents (at, kind) VALUES (1, 'x')")
	finally:
		conn.close()


# --- Chiffres -----------------------------------------------------------------


def test_overview_shows_the_fixture_figures(admin, store):
	_fill(store)
	html = admin.get("/admin?period=7d").text
	readings = re.search(r'<div class="adm-readings">.*?</section>', html, re.S).group(0)
	assert ">5<" in readings  # visits
	assert "▲ 150 %" in readings  # 5 vs 2
	assert "1 min 05 s" in readings  # median of 5, 20, 65, 185, 900 s
	assert "1 blocked" in readings
	assert "1 unanswered" in readings
	assert "Questions failing" in html  # open error on the status line
	assert "Search blocked" in html and "×2" in html
	assert "linkedin" in html.lower()
	assert "/explore" in html


def test_status_line_names_the_open_alert(admin, store):
	_fill(store)
	html = admin.get("/admin").text
	status = re.search(r'<p class="adm-status[^"]*"[^>]*>.*?</p>', html, re.S).group(0)
	assert "adm-status-error" in status
	assert "Questions failing" in status
	assert "Dec 30, 14:00" in status


def test_visits_chart_goes_through_chart_context_with_incident_markers(admin, store):
	_fill(store)
	charts = _charts(admin.get("/admin").text)
	assert charts, "the visits chart is emitted as class=chart-data"
	option = charts[0]["option"]
	assert option["backgroundColor"] == "transparent", "light_option ran (chart_context)"
	series = option["series"][0]
	assert sum(series["data"]) == 5
	assert len(option["xAxis"]["data"]) == len(series["data"]) == 8
	marks = series["markLine"]["data"]
	labels = [m["label"]["formatter"] for m in marks]
	assert any("Questions failing" in label for label in labels)
	assert any("Search blocked ×2" in label for label in labels)
	colors = {m["lineStyle"]["color"] for m in marks}
	assert display.SEVERITY_COLORS["error"] in colors
	assert display.SEVERITY_COLORS["warning"] in colors
	days = option["xAxis"]["data"]
	error_mark = next(m for m in marks if "Questions failing" in m["label"]["formatter"])
	assert days[error_mark["xAxis"]] == "Dec 30"


def test_24h_chart_is_hourly(admin, store):
	_fill(store)
	option = _charts(admin.get("/admin?period=24h").text)[0]["option"]
	hours = option["xAxis"]["data"]
	assert len(hours) == 25
	assert len(set(hours)) == 25, "both ends of the window are told apart"
	assert hours[0] == "Dec 29, 15:00"
	assert hours[9] == "Dec 30, 00:00"
	assert all(re.fullmatch(r"\d\d:00", h) for i, h in enumerate(hours) if i not in (0, 9))
	assert hours[-1] == "15:00"
	assert sum(option["series"][0]["data"]) == 1


def test_visits_view_shows_every_block(admin, store):
	_fill(store)
	html = admin.get("/admin/visits").text
	charts = _charts(html)
	assert len(charts) == 2, "visits per day + duration distribution"
	durations = charts[1]["option"]
	assert durations["xAxis"]["data"] == ["< 10 s", "10–30 s", "30 s–2 min", "2–10 min", "> 10 min"]
	assert durations["series"][0]["data"] == [1, 1, 1, 1, 1]
	for title in ("Landing pages", "Pages viewed", "Where visitors come from", "Devices", "Last 50 visits"):
		assert title in html
	assert "Mobile" in html and "Desktop" in html
	assert 'class="adm-legend"' in html, "incident markers are explained on the Visits chart too"


def test_page_shares_use_every_page_not_only_the_top():
	rows = [(f"/p{i}", 1) for i in range(10)]
	shown = admin_routes._top_shares(rows)
	assert len(shown) == admin_routes.TOP_PAGES
	assert shown[0]["share"] == "10 %", "share of all 10 views, not of the 6 shown"


def test_overview_visits_equal_the_chart_sum_at_the_window_edges(admin, store):
	conn = store.connect()
	for n, started in [(1, NOW), (2, NOW - 7 * DAY), (3, NOW - 14 * DAY)]:
		conn.execute(
			"INSERT INTO visits (id, started, last_seen, landing, referrer, device, visible_ms) VALUES (?,?,?,?,?,?,?)",
			(_v(n), started, started, "/", "direct", "desktop", 1000),
		)
	conn.commit()
	conn.close()
	html = admin.get("/admin?period=7d").text
	option = _charts(html)[0]["option"]
	assert sum(option["series"][0]["data"]) == 2
	readings = re.search(r'<div class="adm-readings">.*?</section>', html, re.S).group(0)
	assert re.search(r'adm-reading-value num">2<', readings), "the figure equals the chart's sum"
	assert "▲ 100 %" in readings, "the visit on the boundary counts in the current window only (2 vs 1)"


def test_last_visits_table_has_no_ip_and_formatted_rows(admin, store):
	_fill(store)
	html = admin.get("/admin/visits").text
	table = re.search(r'<table class="adm-visits-table">.*?</table>', html, re.S).group(0)
	rows = re.findall(r"<tr>\s*<td", table)
	assert len(rows) == 5
	assert "Dec 30, 13:00" in table
	assert "15 min 00 s" in table
	assert not IPV4.search(table)
	assert not IPV6.search(table)
	assert "testclient" not in table


# --- Période -----------------------------------------------------------------


def test_invalid_period_falls_back_to_7_days(admin, store):
	_fill(store)
	html = admin.get("/admin?period=abc").text
	current = re.findall(r'<a[^>]*aria-current="true"[^>]*>([^<]*)</a>', html)
	assert current == ["7 days"]
	assert _charts(html)[0] == _charts(admin.get("/admin?period=7d").text)[0]


@pytest.mark.parametrize(
	("path", "view"),
	[("/admin?period=30d", "/admin"), ("/admin/visits?period=30d", "/admin/visits")],
)
def test_period_links_keep_the_view(admin, path, view):
	html = admin.get(path).text
	nav = re.search(r'<nav class="adm-period".*?</nav>', html, re.S).group(0)
	links = re.findall(r'href="([^"]+)"', nav)
	assert links == [f"{view}?period={p}" for p in ("24h", "7d", "30d", "90d")]
	assert re.search(r'href="' + re.escape(f"{view}?period=30d") + r'"[^>]*aria-current="true"', nav)


def test_view_links_keep_the_period(admin):
	html = admin.get("/admin/visits?period=90d").text
	views = re.search(r'<nav class="adm-views".*?</nav>', html, re.S).group(0)
	assert 'href="/admin?period=90d"' in views
	assert re.search(r'href="/admin/visits\?period=90d"[^>]*aria-current="page"', views)


# --- Mise en forme -----------------------------------------------------------


@pytest.mark.parametrize(
	("ms", "text"),
	[
		(0, "0 s"),
		(450, "< 1 s"),
		(45_000, "45 s"),
		(125_000, "2 min 05 s"),
		(65_432.5, "1 min 05 s"),
		(3_900_000, "1 h 05 min"),
	],
)
def test_format_duration(ms, text):
	assert display.format_duration(ms) == text


@pytest.mark.parametrize(
	("current", "previous", "text"),
	[
		(112, 100, "▲ 12 %"),
		(92, 100, "▼ 8 %"),
		(12, 0, "new"),
		(0, 0, None),
		(None, None, None),
		(100, 100, "same"),
		(1001, 1000, "▲ <1 %"),
		(0, 4, "▼ 100 %"),
	],
)
def test_format_change(current, previous, text):
	change = display.change(current, previous)
	assert (change["text"] if change else None) == text


def test_axis_labels_stay_distinct_across_the_dst_fold():
	first = datetime(2026, 11, 1, 1, 0, tzinfo=TORONTO, fold=0)
	second = datetime(2026, 11, 1, 1, 0, tzinfo=TORONTO, fold=1)
	before = datetime(2026, 11, 1, 0, 0, tzinfo=TORONTO)
	assert display.axis_labels([before, first, second]) == ["Nov 1, 00:00", "01:00", "01:00 EST"]


def test_incident_marks_match_hourly_buckets_by_instant():
	first = datetime(2026, 11, 1, 1, 0, tzinfo=TORONTO, fold=0)
	second = datetime(2026, 11, 1, 1, 0, tzinfo=TORONTO, fold=1)
	assert first == second, "aware datetimes compare equal across the fold"
	timeline = [{"day": second, "kind": "server_error", "severity": "error", "count": 1}]
	marks = display.incident_marks([first, second], timeline)
	assert [m["xAxis"] for m in marks] == [1]


def test_format_time_in_owner_zone():
	assert display.format_time(datetime(2026, 12, 30, 19, 5, tzinfo=ZoneInfo("UTC")).timestamp(), TORONTO) == "Dec 30, 14:05"
