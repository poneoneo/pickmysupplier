import sqlite3
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from web.analytics import queries
from web.analytics.store import AnalyticsStore

TORONTO = ZoneInfo("America/Toronto")
NOW = datetime(2026, 12, 30, 15, 0, tzinfo=TORONTO).timestamp()
DAY = 86400


def _v(n: int) -> str:
	return f"{n:032x}"


@pytest.fixture
def conn(tmp_path):
	store = AnalyticsStore(tmp_path / "a.sqlite")
	connection = store.connect()
	yield connection
	connection.close()
	store.close()


def add_visit(conn, n, started, visible_ms=0, landing="/", referrer="direct", device="desktop"):
	conn.execute(
		"INSERT INTO visits (id, started, last_seen, landing, referrer, device, visible_ms) VALUES (?,?,?,?,?,?,?)",
		(_v(n), started, started, landing, referrer, device, visible_ms),
	)
	conn.commit()


def add_step(conn, n, feature, step, at):
	conn.execute(
		"INSERT INTO feature_events (visit_id, feature, step, at, ms) VALUES (?,?,?,?,NULL)",
		(_v(n), feature, step, at),
	)
	conn.commit()


def add_incident(conn, at, kind, severity, target="t", message="m"):
	conn.execute(
		"INSERT INTO incidents (at, kind, severity, target, message, fingerprint) VALUES (?,?,?,?,?,?)",
		(at, kind, severity, target, message, f"{kind}:{target}"),
	)
	conn.commit()


def test_overview_visits_and_previous_period(conn):
	for i in range(3):
		add_visit(conn, i, NOW - (i + 1) * DAY, visible_ms=(i + 1) * 1000)
	for i in range(10, 12):
		add_visit(conn, i, NOW - 8 * DAY - i)
	add_visit(conn, 99, NOW - 20 * DAY)
	result = queries.overview(conn, "7d", NOW)
	assert result["visits"] == 3
	assert result["visits_prev"] == 2
	assert result["median_visit_ms"] == 2000
	assert result["status"] is None


def test_median_of_three_durations(conn):
	for n, ms in enumerate((5000, 1000, 9000)):
		add_visit(conn, n, NOW - 3600, visible_ms=ms)
	assert queries.overview(conn, "24h", NOW)["median_visit_ms"] == 5000


def test_visit_at_2330_toronto_counts_on_local_day(conn):
	started = datetime(2026, 12, 29, 23, 30, tzinfo=TORONTO).timestamp()
	assert datetime.fromtimestamp(started, ZoneInfo("UTC")).day == 30  # 04:30 UTC le lendemain
	add_visit(conn, 1, started)
	days = dict(queries.visits_per_day(conn, "7d", NOW, TORONTO))
	assert days[date(2026, 12, 29)] == 1
	assert days[date(2026, 12, 30)] == 0


def test_empty_days_are_zero_and_chronological(conn):
	add_visit(conn, 1, NOW - 2 * DAY)
	series = queries.visits_per_day(conn, "7d", NOW, TORONTO)
	days = [d for d, _ in series]
	assert days == sorted(days)
	assert days[-1] == date(2026, 12, 30)
	assert days[0] == date(2026, 12, 23)
	assert sum(n for _, n in series) == 1
	assert [n for _, n in series].count(0) == len(series) - 1


def test_24h_has_25_hourly_buckets_including_partial_oldest(conn):
	add_visit(conn, 1, NOW - 1800)
	add_visit(conn, 2, NOW - 86400 + 60)  # dans l'heure partielle la plus ancienne
	series = queries.visits_per_day(conn, "24h", NOW, TORONTO)
	assert len(series) == 25
	assert all(isinstance(bucket, datetime) for bucket, _ in series)
	assert series[-1][1] + series[-2][1] == 1
	assert series[0][1] == 1
	assert sum(n for _, n in series) == queries.overview(conn, "24h", NOW)["visits"] == 2


def test_dst_fall_back_day_is_not_doubled(conn):
	# 2026-11-01 : retour à l'heure normale à Toronto (25 h) ; 01:30 se produit deux fois.
	first = datetime(2026, 11, 1, 1, 30, tzinfo=TORONTO, fold=0).timestamp()
	second = datetime(2026, 11, 1, 1, 30, tzinfo=TORONTO, fold=1).timestamp()
	assert second - first == 3600
	add_visit(conn, 1, first)
	add_visit(conn, 2, second)
	now = datetime(2026, 11, 2, 12, 0, tzinfo=TORONTO).timestamp()
	series = queries.visits_per_day(conn, "7d", now, TORONTO)
	days = [d for d, _ in series]
	assert len(days) == len(set(days))
	assert dict(series)[date(2026, 11, 1)] == 2
	assert sum(n for _, n in series) == 2
	hourly = queries.visits_per_day(conn, "24h", first + 3600 * 5, TORONTO)
	assert len(hourly) == 25
	assert len({b.timestamp() for b, _ in hourly}) == 25  # les deux 01:00 restent distincts
	assert sum(n for _, n in hourly) == 2


def _fill_nl_funnel(conn, counts=(140, 118, 101, 64)):
	steps = ("opened", "asked", "answered", "chart_shown")
	for n in range(counts[0]):
		add_visit(conn, n, NOW - 3600)
	for index, (step, count) in enumerate(zip(steps, counts, strict=True)):
		for n in range(count):
			add_step(conn, n, "nl_question", step, NOW - 3000 + index)


def test_nl_funnel_and_abandon(conn):
	_fill_nl_funnel(conn)
	assert queries.funnel(conn, "7d", NOW, "nl_question") == [
		("opened", 140),
		("asked", 118),
		("answered", 101),
		("chart_shown", 64),
	]
	rows = {r["feature"]: r for r in queries.features_table(conn, "7d", NOW)}
	assert rows["nl_question"]["visitors"] == 140
	assert rows["nl_question"]["abandon_rate"] == pytest.approx(1 - 64 / 140)
	assert rows["csv_export"]["abandon_rate"] is None
	assert rows["csv_export"]["avg_ms"] is None


def test_funnel_counts_distinct_visits_and_ignores_unknown_visits(conn):
	add_visit(conn, 1, NOW - 3600)
	for _ in range(3):
		add_step(conn, 1, "explore_filters", "changed", NOW - 100)
	add_step(conn, 77, "explore_filters", "changed", NOW - 100)  # visite inconnue
	assert queries.funnel(conn, "7d", NOW, "explore_filters") == [
		("changed", 1),
		("cards_shown", 0),
	]


def test_failures_excluded_from_funnel(conn):
	add_visit(conn, 1, NOW - 3600)
	add_visit(conn, 2, NOW - 3600)
	for step in ("opened", "started", "blocked"):
		add_step(conn, 1, "search", step, NOW - 100)
	add_step(conn, 2, "search", "blocked", NOW - 100)
	add_step(conn, 2, "search", "retried", NOW - 90)
	names = [s for s, _ in queries.funnel(conn, "7d", NOW, "search")]
	assert "blocked" not in names
	assert "retried" not in names
	assert names[-1] == "done"
	assert queries.funnel_failures(conn, "7d", NOW, "search") == [("blocked", 2), ("retried", 1)]
	assert queries.funnel_failures(conn, "7d", NOW, "key") == [("refused", 0)]
	assert queries.funnel_failures(conn, "7d", NOW, "help") == []


def test_avg_ms_in_page_and_whole_page_features(conn):
	add_visit(conn, 1, NOW - 3600, visible_ms=60_000)
	add_visit(conn, 2, NOW - 3600, visible_ms=60_000)
	add_step(conn, 1, "nl_question", "opened", NOW - 200)
	add_step(conn, 1, "nl_question", "asked", NOW - 190)
	add_step(conn, 2, "nl_question", "opened", NOW - 100)  # une seule étape : ignorée
	conn.execute(
		"INSERT INTO page_views (visit_id, path, at, visible_ms) VALUES (?, '/help', ?, 4000)",
		(_v(1), NOW - 50),
	)
	conn.execute(
		"INSERT INTO page_views (visit_id, path, at, visible_ms) VALUES (?, '/help', ?, 2000)",
		(_v(2), NOW - 50),
	)
	add_step(conn, 1, "help", "opened", NOW - 50)
	rows = {r["feature"]: r for r in queries.features_table(conn, "7d", NOW)}
	assert rows["nl_question"]["avg_ms"] == pytest.approx(10_000)
	assert rows["help"]["avg_ms"] == pytest.approx(3000)
	assert rows["help"]["abandon_rate"] is None


def test_features_delta_vs_previous_period(conn):
	for n in range(4):
		add_visit(conn, n, NOW - DAY)
		add_step(conn, n, "csv_export", "clicked", NOW - DAY)
	for n in range(10, 12):
		add_visit(conn, n, NOW - 8 * DAY)
		add_step(conn, n, "csv_export", "clicked", NOW - 8 * DAY)
	rows = {r["feature"]: r for r in queries.features_table(conn, "7d", NOW)}
	assert rows["csv_export"]["visitors"] == 4
	assert rows["csv_export"]["delta"] == pytest.approx(1.0)
	assert rows["help"]["delta"] is None


def test_empty_tables_give_empty_results(conn):
	assert queries.features_table(conn, "7d", NOW) == []
	assert queries.visits_per_day(conn, "7d", NOW, TORONTO)[0][1] == 0
	assert queries.incident_groups(conn, "7d", NOW) == []
	assert queries.journal(conn) == []
	assert queries.top_pages(conn, "7d", NOW) == []
	assert queries.recent_visits(conn, "7d", NOW) == []
	result = queries.overview(conn, "7d", NOW)
	assert result["visits"] == 0
	assert result["median_visit_ms"] is None


def test_missing_tables_give_empty_results():
	bare = sqlite3.connect(":memory:")
	assert queries.overview(bare, "7d", NOW)["visits"] == 0
	assert queries.overview(bare, "7d", NOW)["status"] is None
	assert queries.features_table(bare, "7d", NOW) == []
	assert queries.visits_per_day(bare, "7d", NOW, TORONTO) == []
	assert queries.funnel(bare, "7d", NOW, "search") == []
	assert queries.incident_groups(bare, "7d", NOW) == []
	assert queries.incidents_timeline(bare, "7d", NOW, TORONTO) == []
	assert queries.journal(bare) == []
	assert queries.referrers(bare, "7d", NOW) == []


def test_incident_groups_open_info_and_sorting(conn):
	add_incident(conn, NOW - 2 * DAY, "search_failed", "error", "search_api")
	add_incident(conn, NOW - 3 * DAY, "search_failed", "error", "search_api")
	add_incident(conn, NOW - 3600, "nl_failed", "error", "nl_question")
	add_incident(conn, NOW - 5 * DAY, "key_refused", "warning", "credits")
	add_incident(conn, NOW - 100, "app_started", "info", "app")
	groups = queries.incident_groups(conn, "7d", NOW)
	assert [g["fingerprint"] for g in groups] == [
		"nl_failed:nl_question",
		"search_failed:search_api",
		"key_refused:credits",
	]
	assert [g["open"] for g in groups] == [True, False, False]
	failed = groups[1]
	assert failed["count"] == 2
	assert failed["first"] == NOW - 3 * DAY
	assert failed["last"] == NOW - 2 * DAY
	assert [
		g["fingerprint"] for g in queries.incident_groups(conn, "7d", NOW, severity="info")
	] == ["app_started:app"]
	only = queries.incident_groups(conn, "7d", NOW, kind="key_refused")
	assert [g["fingerprint"] for g in only] == ["key_refused:credits"]


def test_status_prefers_error_then_warning_within_24h(conn):
	assert queries.overview(conn, "7d", NOW)["status"] is None
	add_incident(conn, NOW - 2 * DAY, "server_error", "error")
	add_incident(conn, NOW - 600, "key_refused", "warning", "credits")
	add_incident(conn, NOW - 300, "app_started", "info", "app")
	status = queries.overview(conn, "7d", NOW)["status"]
	assert status == {
		"kind": "key_refused",
		"target": "credits",
		"at": NOW - 600,
		"severity": "warning",
	}
	add_incident(conn, NOW - 1200, "nl_failed", "error", "nl_question")
	assert queries.overview(conn, "7d", NOW)["status"]["kind"] == "nl_failed"


def test_journal_newest_first_all_severities(conn):
	add_incident(conn, NOW - 30, "a", "info")
	add_incident(conn, NOW - 10, "b", "error")
	add_incident(conn, NOW - 20, "c", "warning")
	assert [r["kind"] for r in queries.journal(conn)] == ["b", "c", "a"]
	assert len(queries.journal(conn, limit=2)) == 2


def test_pages_referrers_devices_landing_recent(conn):
	add_visit(conn, 1, NOW - 100, landing="/explore", referrer="google", device="mobile")
	add_visit(conn, 2, NOW - 200, landing="/", referrer="google", device="desktop")
	for path in ("/", "/", "/help"):
		conn.execute(
			"INSERT INTO page_views (visit_id, path, at, visible_ms) VALUES (?,?,?,0)",
			(_v(1), path, NOW - 90),
		)
	conn.execute(
		"INSERT INTO page_views (visit_id, path, at, visible_ms) VALUES (?,?,?,0)",
		(_v(55), "/", NOW - 90),
	)
	assert queries.top_pages(conn, "7d", NOW) == [("/", 2), ("/help", 1)]
	assert queries.referrers(conn, "7d", NOW) == [("google", 2)]
	assert sorted(queries.devices(conn, "7d", NOW)) == [("desktop", 1), ("mobile", 1)]
	assert sorted(queries.landing_pages(conn, "7d", NOW)) == [("/", 1), ("/explore", 1)]
	recent = queries.recent_visits(conn, "7d", NOW, limit=1)
	assert len(recent) == 1
	assert recent[0]["landing"] == "/explore"
	assert recent[0]["pages"] == 3


def test_incidents_timeline_counts_per_local_day(conn):
	late = datetime(2026, 12, 29, 23, 30, tzinfo=TORONTO).timestamp()
	add_incident(conn, late, "server_error", "error", "/x")
	add_incident(conn, late + 10, "server_error", "error", "/y")
	assert queries.incidents_timeline(conn, "7d", NOW, TORONTO) == [
		{"day": date(2026, 12, 29), "kind": "server_error", "severity": "error", "count": 2}
	]


def test_admin_timezone_default_and_invalid(monkeypatch):
	monkeypatch.delenv("ADMIN_TIMEZONE", raising=False)
	assert str(queries.admin_timezone()) == "America/Toronto"
	monkeypatch.setenv("ADMIN_TIMEZONE", "Europe/Paris")
	assert str(queries.admin_timezone()) == "Europe/Paris"
	monkeypatch.setenv("ADMIN_TIMEZONE", "Nowhere/Land")
	assert str(queries.admin_timezone()) == "America/Toronto"


def _row(conn, feature, period="7d"):
	return {r["feature"]: r for r in queries.features_table(conn, period, NOW)}[feature]


def test_blocked_search_is_a_failure_not_an_abandon(conn):
	for n in range(4):
		add_visit(conn, n, NOW - 3600)
		add_step(conn, n, "search", "opened", NOW - 500)
	add_step(conn, 0, "search", "blocked", NOW - 400)  # échec
	add_step(conn, 1, "search", "done", NOW - 400)  # succès
	add_step(conn, 2, "search", "blocked", NOW - 400)  # bloquée puis réussie
	add_step(conn, 2, "search", "done", NOW - 300)
	# visite 3 : ouverte seulement -> seul vrai abandon
	assert _row(conn, "search")["abandon_rate"] == pytest.approx(1 / 4)


def test_searches_started_includes_retries_and_blocked_is_subset(conn):
	add_visit(conn, 1, NOW - 3600)
	for step in ("started", "blocked", "retried", "blocked"):
		add_step(conn, 1, "search", step, NOW - 100)
	result = queries.overview(conn, "7d", NOW)
	assert result["searches_started"] == 2
	assert result["searches_blocked"] == 2


def test_questions_unanswered_is_asked_minus_answered(conn):
	add_visit(conn, 1, NOW - 3600)
	for step in ("asked", "asked", "asked", "answered"):
		add_step(conn, 1, "nl_question", step, NOW - 100)
	result = queries.overview(conn, "7d", NOW)
	assert result["questions_asked"] == 3
	assert result["questions_unanswered"] == 2
	add_step(conn, 1, "nl_question", "answered", NOW - 90)
	add_step(conn, 1, "nl_question", "answered", NOW - 80)
	assert queries.overview(conn, "7d", NOW)["questions_unanswered"] == 0  # jamais négatif


def test_24h_incident_timeline_uses_hourly_keys(conn):
	add_incident(conn, NOW - 1800, "server_error", "error", "/x")
	timeline = queries.incidents_timeline(conn, "24h", NOW, TORONTO)
	slots = [bucket for bucket, _ in queries.visits_per_day(conn, "24h", NOW, TORONTO)]
	assert len(timeline) == 1
	assert isinstance(timeline[0]["day"], datetime)
	assert timeline[0]["day"] in slots


def test_timeline_keeps_only_app_started_among_info(conn):
	add_incident(conn, NOW - 100, "app_started", "info", "app")
	add_incident(conn, NOW - 100, "rate_limited", "info", "/t")
	add_incident(conn, NOW - 100, "key_refused", "warning", "credits")
	kinds = {e["kind"] for e in queries.incidents_timeline(conn, "7d", NOW, TORONTO)}
	assert kinds == {"app_started", "key_refused"}


def test_in_page_avg_ms_is_capped_by_visit_visible_time(conn):
	add_visit(conn, 1, NOW - 3600, visible_ms=3000)
	add_step(conn, 1, "nl_question", "opened", NOW - 1000)
	add_step(conn, 1, "nl_question", "asked", NOW - 100)  # 900 s d'écart, 3 s visibles
	assert _row(conn, "nl_question")["avg_ms"] == pytest.approx(3000)


def test_unknown_period_falls_back_to_7d(conn):
	add_visit(conn, 1, NOW - 3 * DAY)
	assert queries.normalize_period("bogus") == "7d"
	assert queries.normalize_period("30d") == "30d"
	assert queries.overview(conn, "bogus", NOW) == queries.overview(conn, "7d", NOW)
	assert queries.visits_per_day(conn, "bogus", NOW, TORONTO) == queries.visits_per_day(
		conn, "7d", NOW, TORONTO
	)
	assert queries.top_pages(conn, "bogus", NOW) == []


def test_overview_previous_period_figures(conn):
	add_visit(conn, 1, NOW - DAY, visible_ms=1000)
	add_visit(conn, 2, NOW - 9 * DAY, visible_ms=4000)
	add_visit(conn, 3, NOW - 9 * DAY, visible_ms=8000)
	add_step(conn, 1, "search", "started", NOW - DAY)
	for step in ("started", "blocked", "retried"):
		add_step(conn, 2, "search", step, NOW - 9 * DAY)
	for step in ("asked", "asked", "answered"):
		add_step(conn, 3, "nl_question", step, NOW - 9 * DAY)
	result = queries.overview(conn, "7d", NOW)
	assert (result["visits"], result["visits_prev"]) == (1, 2)
	assert (result["median_visit_ms"], result["median_visit_ms_prev"]) == (1000, 6000)
	assert (result["searches_started"], result["searches_started_prev"]) == (1, 2)
	assert (result["searches_blocked"], result["searches_blocked_prev"]) == (0, 1)
	assert (result["questions_asked"], result["questions_asked_prev"]) == (0, 2)
	assert (result["questions_unanswered"], result["questions_unanswered_prev"]) == (0, 1)


def test_visit_durations_buckets(conn):
	for n, ms in enumerate((0, 9_999, 10_000, 29_999, 30_000, 119_999, 120_000, 599_999, 600_000, 4 * 3600_000)):
		add_visit(conn, n, NOW - 3600, visible_ms=ms)
	add_visit(conn, 50, NOW - 20 * DAY, visible_ms=5_000)  # hors période
	assert queries.visit_durations(conn, "7d", NOW) == [
		("< 10 s", 2),
		("10–30 s", 2),
		("30 s–2 min", 2),
		("2–10 min", 2),
		("> 10 min", 2),
	]


def test_visit_durations_empty_period_and_no_tables(conn):
	assert queries.visit_durations(conn, "7d", NOW) == []
	bare = sqlite3.connect(":memory:")
	assert queries.visit_durations(bare, "7d", NOW) == []
	bare.close()


def test_overview_bounds_match_the_chart(conn):
	add_visit(conn, 1, NOW)  # fin de période : incluse
	add_visit(conn, 2, NOW - 7 * DAY)  # début de période : période courante seulement
	add_visit(conn, 3, NOW - 14 * DAY)  # début de la période précédente
	result = queries.overview(conn, "7d", NOW)
	assert result["visits"] == 2 == sum(n for _, n in queries.visits_per_day(conn, "7d", NOW, TORONTO))
	assert result["visits_prev"] == 1


def test_funnel_conversion_never_exceeds_the_previous_step(conn):
	"""Non-nested steps: visits that asked without opening keep their raw count but never inflate the rate."""
	for n in range(4):
		add_visit(conn, n, NOW - 3600)
	plan = {"opened": [0], "asked": [0, 1, 2], "answered": [1, 2, 3], "chart_shown": [3]}
	for index, (step, visits) in enumerate(plan.items()):
		for n in visits:
			add_step(conn, n, "nl_question", step, NOW - 3000 + index)
	add_step(conn, 77, "nl_question", "asked", NOW - 100)  # visite inconnue
	assert queries.funnel_conversion(conn, "7d", NOW, "nl_question") == [
		("opened", 1, None),
		("asked", 3, 1),
		("answered", 3, 2),
		("chart_shown", 1, 1),
	]
	for index, (_step, _count, kept) in enumerate(queries.funnel_conversion(conn, "7d", NOW, "nl_question")):
		if index:
			assert kept <= queries.funnel(conn, "7d", NOW, "nl_question")[index - 1][1]


def test_funnel_conversion_side_cases(conn):
	add_visit(conn, 1, NOW - 3600)
	add_step(conn, 1, "search", "blocked", NOW - 100)
	names = [s for s, _c, _k in queries.funnel_conversion(conn, "7d", NOW, "search")]
	assert "blocked" not in names and "retried" not in names
	assert queries.funnel_conversion(conn, "7d", NOW, "nope") == []
	assert queries.funnel_conversion(conn, "7d", NOW, "help") == [("opened", 0, None)]
