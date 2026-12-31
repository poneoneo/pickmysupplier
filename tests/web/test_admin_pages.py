"""Page admin : vues (ensemble, Visites, Fonctionnalités, Incidents et journal), états vides, chiffres, période."""

import html as html_lib
import json
import re
import sqlite3
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from web.admin import auth, display
from web.admin import routes as admin_routes
from web.admin.passwords import hash_password
from web.analytics import service
from web.analytics.events import FEATURES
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


@pytest.mark.parametrize(
	"path",
	[
		"/admin",
		"/admin/visits",
		"/admin/visits?period=30d",
		"/admin/features",
		"/admin/features/funnel?feature=nl_question",
		"/admin/features/funnel?feature=../x",
		"/admin/incidents?severity=error",
	],
)
def test_signed_out_is_redirected_to_login(client, store, path):
	response = client.get(path, follow_redirects=False)
	assert response.status_code == 303
	assert response.headers["location"] == "/admin/login"


@pytest.mark.parametrize(
	"path", ["/admin/visits", "/admin/features", "/admin/features/funnel?feature=nl_question", "/admin/incidents"]
)
def test_disabled_admin_is_404(client, store, monkeypatch, path):
	monkeypatch.delenv("ADMIN_PASSWORD_HASH")
	assert client.get(path, follow_redirects=False).status_code == 404


@pytest.mark.parametrize("path", ["/admin", "/admin/visits", "/admin/features", "/admin/incidents"])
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


# --- Fonctionnalités ---------------------------------------------------------


def _funnel_fill(store: AnalyticsStore, feature: str, steps: list[tuple[str, int]], base: int = 100) -> None:
	"""Visits ``base``, ``base + 1``… one hour ago; visit ``i`` reaches step ``s`` when ``i < n_s``."""
	conn = store.connect()
	total = max(n for _step, n in steps)
	for i in range(total):
		started = NOW - 3600
		conn.execute(
			"INSERT OR IGNORE INTO visits (id, started, last_seen, landing, referrer, device, visible_ms) "
			"VALUES (?,?,?,?,?,?,?)",
			(_v(base + i), started, started, "/explore", "direct", "desktop", 600_000),
		)
		for offset, (step, n) in enumerate(steps):
			if i < n:
				conn.execute(
					"INSERT INTO feature_events (visit_id, feature, step, at, ms) VALUES (?,?,?,?,NULL)",
					(_v(base + i), feature, step, started + 10 + offset),
				)
	conn.commit()
	conn.close()


def _feature_rows(html: str) -> list[str]:
	"""Feature keys of the rows of the features table, in order."""
	table = re.search(r'<table class="adm-table adm-features">.*?</table>', html, re.S).group(0)
	return re.findall(r'<tr[^>]*data-admin-feature="([a-z_]+)"', table)


def test_features_table_lists_every_feature_with_data(admin, store):
	for index, feature in enumerate(FEATURES):
		_funnel_fill(store, feature, [(FEATURES[feature][0], index + 1)], base=100 * (index + 1))
	html = admin.get("/admin/features?period=7d").text
	rows = _feature_rows(html)
	assert sorted(rows) == sorted(FEATURES)
	assert rows[0] == "help", "most used first (help has 7 visitors)"
	for label in display.FEATURE_LABELS.values():
		assert label in html


def test_features_table_shows_only_features_with_data(admin, store):
	_fill(store)
	html = admin.get("/admin/features?period=7d").text
	assert _feature_rows(html) == ["nl_question", "search"]
	table = re.search(r'<table class="adm-table adm-features">.*?</table>', html, re.S).group(0)
	row = re.search(r'<tr[^>]*data-admin-feature="search".*?</tr>', table, re.S).group(0)
	assert ">2<" in row, "visits 1 and 2 used search"
	assert "—" in row, "no abandon rate without a first step: a dash, never 0 %"
	assert not re.search(r"(?<!\d)0 %", table), "no 0 % for missing data"
	assert "first to last step" in html, "the average time is explained"


def test_feature_rows_load_the_funnel_with_htmx_and_without_js(admin, store):
	_fill(store)
	html = html_lib.unescape(admin.get("/admin/features?period=30d").text)
	row = re.search(r'<tr[^>]*data-admin-feature="nl_question".*?</tr>', html, re.S).group(0)
	link = re.search(r"<a [^>]*>", row).group(0)
	assert 'href="/admin/features?period=30d&feature=nl_question' in link
	assert 'hx-get="/admin/features/funnel?feature=nl_question&period=30d"' in link
	assert 'hx-target="#funnel-panel"' in link
	assert 'id="funnel-panel"' in html
	assert "htmx-2.0.4.min.js?v=" in html


def test_funnel_fragment_has_the_right_numbers(admin, store):
	_funnel_fill(store, "nl_question", [("opened", 10), ("asked", 8), ("answered", 6), ("chart_shown", 3)])
	response = admin.get("/admin/features/funnel?feature=nl_question&period=7d", headers={"HX-Request": "true"})
	assert response.status_code == 200
	assert response.headers["cache-control"] == "no-store"
	fragment = response.text
	assert "<html" not in fragment, "a fragment, not a page"
	steps = re.search(r'<ol class="adm-funnel">.*?</ol>', fragment, re.S).group(0)
	counts = [int(n) for n in re.findall(r'class="num adm-funnel-count">(\d+)<', steps)]
	assert counts == [10, 8, 6, 3]
	assert re.findall(r'class="num adm-funnel-rate">([^<]+)<', steps) == ["80 %", "75 %", "50 %"]
	for label in ("Opened the question box", "Asked a question", "Got an answer", "Saw the chart"):
		assert label in steps
	assert "Questions in plain English" in fragment


def test_full_page_opens_the_requested_funnel(admin, store):
	_fill(store)
	_funnel_fill(store, "search", [("opened", 4), ("started", 3)], base=200)
	html = admin.get("/admin/features?period=7d&feature=search").text
	panel = re.search(r'<section[^>]*id="funnel-panel".*?</section>', html, re.S).group(0)
	assert "Live search" in panel
	assert "Opened the page" in panel


def test_funnel_failures_are_shown_apart_from_the_steps(admin, store):
	_funnel_fill(
		store,
		"search",
		[("opened", 5), ("estimated", 4), ("started", 4), ("first_page", 3), ("done", 2), ("blocked", 1), ("retried", 1)],
	)
	fragment = admin.get("/admin/features/funnel?feature=search&period=7d").text
	steps = re.search(r'<ol class="adm-funnel">.*?</ol>', fragment, re.S).group(0)
	assert "Blocked" not in steps and "Retried" not in steps
	failures = re.search(r'<ul class="adm-failures">.*?</ul>', fragment, re.S).group(0)
	assert "Blocked by the marketplace" in failures
	assert "Retried in the other mode" in failures
	assert re.findall(r'class="num adm-funnel-count">(\d+)<', failures) == ["1", "1"]
	assert "Failures" in fragment and "not drop-off" in fragment


@pytest.mark.parametrize("feature", ["../x", "nope", "", "search/../../etc"])
def test_unknown_feature_is_404(admin, store, feature):
	response = admin.get("/admin/features/funnel", params={"feature": feature, "period": "7d"})
	assert response.status_code == 404
	assert response.headers["cache-control"] == "no-store"


def test_missing_feature_is_404(admin, store):
	assert admin.get("/admin/features/funnel?period=7d").status_code == 404


def test_unknown_feature_on_the_full_page_is_ignored(admin, store):
	_fill(store)
	response = admin.get("/admin/features?period=7d&feature=../x")
	assert response.status_code == 200
	assert "../x" not in response.text


def test_empty_database_features_and_funnel(admin, store):
	html = admin.get("/admin/features").text
	assert "No feature used in this period yet." in html
	assert "0 %" not in html and "NaN" not in html and "None" not in html
	fragment = admin.get("/admin/features/funnel?feature=nl_question").text
	assert "No visit used this feature in this period." in fragment
	assert "0 %" not in fragment


# --- Incidents et journal ----------------------------------------------------


def _incidents_fill(store: AnalyticsStore) -> None:
	"""One error, one warning group (×2) and one info event."""
	conn = store.connect()
	for at, kind, severity, target, message in [
		(NOW - 3600, "nl_failed", "error", "nl_question", "A question failed (TimeoutError)"),
		(NOW - 2 * DAY, "search_blocked", "warning", "search_api", "The marketplace blocked a live search"),
		(NOW - 2 * DAY + 60, "search_blocked", "warning", "search_api", "The marketplace blocked a live search"),
		(NOW - 3 * DAY, "rate_limited", "info", "/nl", "Question limit reached"),
	]:
		conn.execute(
			"INSERT INTO incidents (at, kind, severity, target, message, fingerprint) VALUES (?,?,?,?,?,?)",
			(at, kind, severity, target, message, f"{kind}:{target}"),
		)
	conn.commit()
	conn.close()


def _groups(html: str) -> str:
	return re.search(r'<table class="adm-table adm-groups">.*?</table>', html, re.S).group(0)


def test_incidents_default_shows_errors_and_warnings(admin, store):
	_incidents_fill(store)
	groups = _groups(admin.get("/admin/incidents?period=7d").text)
	assert "Questions failing" in groups
	assert "Search blocked" in groups
	assert "Limit reached" not in groups
	row = re.search(r"<tr[^>]*>(?:(?!</tr>).)*Search blocked.*?</tr>", groups, re.S).group(0)
	assert ">2<" in row
	assert "Dec 28, 15:00" in row and "Dec 28, 15:01" in row, "first and last, in the owner's zone"
	error_row = re.search(r"<tr[^>]*>(?:(?!</tr>).)*Questions failing.*?</tr>", groups, re.S).group(0)
	assert "open" in error_row


def test_incidents_severity_filter(admin, store):
	_incidents_fill(store)
	groups = _groups(admin.get("/admin/incidents?period=7d&severity=error").text)
	assert "Questions failing" in groups
	assert "Search blocked" not in groups
	info = _groups(admin.get("/admin/incidents?period=7d&severity=info").text)
	assert "Limit reached" in info and "Questions failing" not in info


def test_incidents_kind_filter(admin, store):
	_incidents_fill(store)
	groups = _groups(admin.get("/admin/incidents?period=7d&kind=search_blocked").text)
	assert "Search blocked" in groups and "Questions failing" not in groups


@pytest.mark.parametrize("query", ["severity=bogus", "kind=bogus", "severity=ERROR&kind=../x", "severity="])
def test_unknown_incident_filters_are_ignored(admin, store, query):
	_incidents_fill(store)
	default = _groups(admin.get("/admin/incidents?period=7d").text)
	response = admin.get(f"/admin/incidents?period=7d&{query}")
	assert response.status_code == 200
	assert _groups(response.text) == default
	assert "bogus" not in response.text and "../x" not in response.text


def test_filter_links_keep_the_period_and_the_other_filter(admin, store):
	_incidents_fill(store)
	html = html_lib.unescape(admin.get("/admin/incidents?period=30d&severity=error").text)
	kinds = re.search(r'<nav class="adm-filter" aria-label="Kind".*?</nav>', html, re.S).group(0)
	assert 'href="/admin/incidents?period=30d&severity=error&kind=search_blocked"' in kinds
	period_nav = re.search(r'<nav class="adm-period".*?</nav>', html, re.S).group(0)
	assert 'href="/admin/incidents?period=90d&severity=error"' in period_nav
	severities = re.search(r'<nav class="adm-filter" aria-label="Severity".*?</nav>', html, re.S).group(0)
	assert re.search(r'href="/admin/incidents\?period=30d&severity=error"[^>]*aria-current="true"', severities)


def test_journal_is_capped_at_200_rows_newest_first(admin, store):
	conn = store.connect()
	for i in range(250):
		conn.execute(
			"INSERT INTO incidents (at, kind, severity, target, message, fingerprint) VALUES (?,?,?,?,?,?)",
			(NOW - 60 * i, "server_error", "error", f"/p{i}", "Unhandled ValueError", f"server_error:/p{i}"),
		)
	conn.commit()
	conn.close()
	html = admin.get("/admin/incidents").text
	journal = re.search(r'<table class="adm-table adm-journal">.*?</table>', html, re.S).group(0)
	rows = re.findall(r"<tr>\s*<td", journal)
	assert len(rows) == 200
	assert journal.index("/p0<") < journal.index("/p1<"), "newest first"
	assert "/p199<" in journal and "/p200<" not in journal
	assert "Dec 30, 15:00" in journal, "times in the owner's zone"


def test_journal_shows_info_events(admin, store):
	_incidents_fill(store)
	html = admin.get("/admin/incidents").text
	journal = re.search(r'<table class="adm-table adm-journal">.*?</table>', html, re.S).group(0)
	assert "Limit reached" in journal and "Questions failing" in journal


def test_empty_database_incidents(admin, store):
	html = admin.get("/admin/incidents").text
	assert "No errors or warnings in this period." in html
	assert "No server event recorded yet." in html
	assert "0 %" not in html and "NaN" not in html and "None" not in html


@pytest.mark.parametrize("path", ["/admin/features", "/admin/incidents", "/admin/features/funnel?feature=search"])
def test_broken_database_new_views_say_unavailable(client, store, tmp_path, path):
	response = client.post("/admin/login", data={"password": PASSWORD, "csrf_token": client.csrf}, follow_redirects=False)
	assert response.status_code == 303
	broken = tmp_path / "broken.sqlite"
	broken.write_bytes(b"this is not a database at all" * 100)
	service.set_analytics(service.Analytics(AnalyticsStore(broken), Notifier(topic=None)))
	response = client.get(path)
	assert response.status_code == 200
	html = response.text
	assert "Unavailable: the analytics database could not be read." in html
	for empty in (
		"No feature used in this period yet",
		"No errors or warnings in this period",
		"No server event recorded yet",
		"No visit used this feature",
		"No incident matches",
	):
		assert empty not in html, f"missing data must not read as zero or all good: {empty}"
	assert "0 %" not in html


# --- « Ne pas compter ce navigateur » ---------------------------------------


@pytest.mark.parametrize("path", ["/admin", "/admin/visits", "/admin/features", "/admin/incidents"])
def test_no_track_toggle_is_on_every_admin_page(admin, path):
	html = admin.get(path).text
	top = re.search(r'<header class="adm-top">.*?</header>', html, re.S).group(0)
	button = re.search(r"<button[^>]*data-no-track[^>]*>", top).group(0)
	assert 'type="button"' in button
	assert 'aria-pressed="false"' in button
	assert "Don&#39;t count this browser" in top or "Don't count this browser" in top
	assert "this browser only" in top.lower()
	assert re.search(r'src="/static/js/admin\.js\?v=[0-9a-f]{10}"', html)
	assert "<script>" not in html and "onclick" not in html, "no inline script"


def test_no_track_js_is_the_only_writer_of_pms_no_track():
	root = Path(__file__).resolve().parents[2] / "web"
	writers = []
	for path in [*root.rglob("*.js"), *root.rglob("*.html")]:
		if "vendor" in path.parts:
			continue
		text = path.read_text(encoding="utf-8")
		writes = re.search(
			r"(?:setItem|removeItem)\s*\(\s*(?:['\"]pms_no_track|NO_TRACK)|pms_no_track['\"]?\]?\s*=(?!=)", text
		)
		if writes:
			writers.append(path.relative_to(root).as_posix())
	assert writers == ["static/js/count_switch.js"]
	script = (root / "static" / "js" / "count_switch.js").read_text(encoding="utf-8")
	assert "pms_no_track" in script
	assert "setItem(" in script and "removeItem(" in script
	assert "'1'" in script, "track.js reads exactly '1'"
	assert "try" in script and "catch" in script


def test_info_kind_under_the_default_severity_points_to_info(admin, store):
	_incidents_fill(store)
	html = admin.get("/admin/incidents?period=7d&kind=rate_limited").text
	assert "No incident matches these filters in this period." in html
	assert "choose Info" in html
	info = _groups(admin.get("/admin/incidents?period=7d&kind=rate_limited&severity=info").text)
	assert "Limit reached" in info


def test_every_feature_and_step_has_a_label():
	assert set(display.FEATURE_LABELS) == set(FEATURES)
	assert set(display.STEP_LABELS) == {(feature, step) for feature, steps in FEATURES.items() for step in steps}


def test_funnel_rates_stay_at_or_below_100_percent_with_non_nested_steps(admin, store):
	conn = store.connect()
	for n in range(4):
		conn.execute(
			"INSERT INTO visits (id, started, last_seen, landing, referrer, device, visible_ms) VALUES (?,?,?,?,?,?,?)",
			(_v(300 + n), NOW - 3600, NOW - 3600, "/explore", "direct", "desktop", 600_000),
		)
	plan = {"opened": [0], "asked": [0, 1, 2], "answered": [1, 2], "chart_shown": [1]}
	for index, (step, visits) in enumerate(plan.items()):
		for n in visits:
			conn.execute(
				"INSERT INTO feature_events (visit_id, feature, step, at, ms) VALUES (?,?,?,?,NULL)",
				(_v(300 + n), "nl_question", step, NOW - 3000 + index),
			)
	conn.commit()
	conn.close()
	fragment = admin.get("/admin/features/funnel?feature=nl_question&period=7d").text
	steps = re.search(r'<ol class="adm-funnel">.*?</ol>', fragment, re.S).group(0)
	assert [int(n) for n in re.findall(r'class="num adm-funnel-count">(\d+)<', steps)] == [1, 3, 2, 1], "raw counts"
	rates = re.findall(r'class="num adm-funnel-rate">([^<]+)<', steps)
	assert rates == ["100 %", "67 %", "50 %"]
	assert all(int(r.split()[0]) <= 100 for r in rates)
	assert "Biggest drop" in fragment and "where <span class=\"num\">50 %</span> went on" in fragment


def test_funnel_side_heading_and_live_region(admin, store):
	_funnel_fill(store, "search", [("opened", 3), ("blocked", 1), ("retried", 1)])
	html = admin.get("/admin/features?period=7d&feature=search").text
	assert "Failures and retries" in html
	panel_tag = re.search(r'<section[^>]*id="funnel-panel"[^>]*>', html).group(0)
	assert "aria-live" not in panel_tag, "the whole funnel is not read out on every swap"
	status = re.search(r'<p[^>]*id="funnel-status"[^>]*>(.*?)</p>', html, re.S)
	assert status and 'aria-live="polite"' in status.group(0)
	assert status.group(1).strip() == "", "nothing announced on page load"
	panel = re.search(r'<section[^>]*id="funnel-panel".*?</section>', html, re.S).group(0)
	assert 'id="funnel-status"' not in panel, "the live region survives the swap"


def test_toggle_note_is_not_a_live_region_on_load(admin):
	html = admin.get("/admin").text
	note = re.search(r"<span[^>]*data-no-track-note[^>]*>", html).group(0)
	assert "aria-live" not in note
	script = (Path(__file__).resolve().parents[2] / "web" / "static" / "js" / "count_switch.js").read_text(encoding="utf-8")
	assert "setAttribute('aria-live', 'polite')" in script


def test_selected_row_moves_after_the_swap_not_on_click():
	script = (Path(__file__).resolve().parents[2] / "web" / "static" / "js" / "admin.js").read_text(encoding="utf-8")
	after_swap = script[script.index("htmx:afterSwap") :]
	assert "requestConfig" in after_swap and "aria-current" in after_swap
	assert "addEventListener('click'" not in script.replace("button.addEventListener('click'", "")
