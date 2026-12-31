"""Service d'analyse : liaison magasin + notifieur, sans jamais lever d'exception."""

import asyncio
import sqlite3
from pathlib import Path

import pytest

from web import main as web_main
from web.analytics import service
from web.analytics.events import MAX_VISIT_MS, Beacon
from web.analytics.store import AnalyticsStore

VID = "a" * 32


class Clock:
	def __init__(self, now: float = 1_000_000.0) -> None:
		self.now = now

	def __call__(self) -> float:
		return self.now


class FakeNotifier:
	def __init__(self) -> None:
		self.visits: list[tuple[str, str, str]] = []
		self.incidents: list[tuple[str, str, str, str]] = []
		self.flushes = 0

	def visit(self, landing: str, device: str, referrer: str) -> None:
		self.visits.append((landing, device, referrer))

	def incident(self, kind: str, severity: str, target: str, message: str) -> None:
		self.incidents.append((kind, severity, target, message))

	def flush_digest(self) -> None:
		self.flushes += 1


@pytest.fixture
def parts(tmp_path):
	clock = Clock()
	store = AnalyticsStore(tmp_path / "db" / "analytics.sqlite", clock=clock)
	notifier = FakeNotifier()
	analytics = service.Analytics(store, notifier, clock=clock)
	yield analytics, store, notifier, clock
	store.close()


def rows(store: AnalyticsStore, sql: str) -> list[tuple]:
	conn = store.connect()
	try:
		return conn.execute(sql).fetchall()
	finally:
		conn.close()


def test_start_records_the_visit_and_notifies_once(parts):
	analytics, store, notifier, _ = parts
	start = {"t": "start", "path": "/explore", "ref": "linkedin", "dev": "desktop"}
	analytics.handle_beacon(Beacon(VID, [start, {"t": "view", "path": "/explore"}]))
	analytics.handle_beacon(Beacon(VID, [start]))
	assert rows(store, "SELECT id, landing, referrer, device FROM visits") == [(VID, "/explore", "linkedin", "desktop")]
	assert rows(store, "SELECT visit_id, path FROM page_views") == [(VID, "/explore")]
	assert notifier.visits == [("/explore", "desktop", "linkedin")]


def test_beat_and_step_are_stored(parts):
	analytics, store, _, _ = parts
	analytics.handle_beacon(
		Beacon(
			VID,
			[
				{"t": "start", "path": "/", "ref": "direct", "dev": "mobile"},
				{"t": "view", "path": "/"},
				{"t": "beat", "path": "/", "ms": 5000},
				{"t": "step", "f": "help", "s": "opened"},
			],
		)
	)
	assert rows(store, "SELECT visible_ms FROM visits") == [(5000,)]
	assert rows(store, "SELECT visible_ms FROM page_views") == [(5000,)]
	assert rows(store, "SELECT visit_id, feature, step FROM feature_events") == [(VID, "help", "opened")]


def test_visible_time_is_capped_per_visit(parts):
	analytics, store, _, _ = parts
	analytics.handle_beacon(Beacon(VID, [{"t": "start", "path": "/", "ref": "direct", "dev": "desktop"}]))
	beats = [{"t": "beat", "path": "/", "ms": 20_000}] * 20
	for _ in range(MAX_VISIT_MS // (20_000 * 20) + 5):
		analytics.handle_beacon(Beacon(VID, beats))
	assert rows(store, "SELECT visible_ms FROM visits") == [(MAX_VISIT_MS,)]


def test_server_step_is_stored_only_with_a_valid_visit_id(parts):
	analytics, store, _, _ = parts
	store.start_visit(VID, "/", "direct", "desktop")
	analytics.server_step(VID, "search", "done")
	analytics.server_step("not-a-visit", "search", "done")
	analytics.server_step(None, "search", "blocked")
	assert rows(store, "SELECT visit_id, step FROM feature_events ORDER BY rowid") == [(VID, "done")]


def test_incident_is_stored_truncated_and_notified(parts):
	analytics, store, notifier, _ = parts
	analytics.incident("server_error", "error", "/explore", "x" * 500)
	[(kind, severity, target, message)] = rows(store, "SELECT kind, severity, target, message FROM incidents")
	assert (kind, severity, target) == ("server_error", "error", "/explore")
	assert len(message) == 200
	assert notifier.incidents == [("server_error", "error", "/explore", "x" * 200)]


def test_rate_limited_is_stored_at_most_once_per_minute_per_fingerprint(parts):
	analytics, store, _, clock = parts
	analytics.incident("rate_limited", "info", "/t", "limit reached")
	analytics.incident("rate_limited", "info", "/t", "limit reached")
	analytics.incident("rate_limited", "info", "/nl", "limit reached")
	clock.now += 61
	analytics.incident("rate_limited", "info", "/t", "limit reached")
	assert rows(store, "SELECT target FROM incidents ORDER BY rowid") == [("/t",), ("/nl",), ("/t",)]


def test_server_error_is_stored_once_per_minute_but_always_notified(parts):
	analytics, store, notifier, clock = parts
	for _ in range(3):
		analytics.incident("server_error", "error", "/explore", "Unhandled RuntimeError")
	analytics.incident("server_error", "error", "/search", "Unhandled RuntimeError")
	clock.now += 61
	analytics.incident("server_error", "error", "/explore", "Unhandled RuntimeError")
	assert rows(store, "SELECT target FROM incidents ORDER BY rowid") == [("/explore",), ("/search",), ("/explore",)]
	assert len(notifier.incidents) == 5, "the notifier dedupes on its own and counts repeats"


def test_other_incidents_are_not_throttled(parts):
	analytics, store, _, _ = parts
	analytics.incident("search_blocked", "warning", "api", "Blocked")
	analytics.incident("search_blocked", "warning", "api", "Blocked")
	assert len(rows(store, "SELECT * FROM incidents")) == 2


def test_hourly_purges_old_rows_and_flushes_the_digest(parts):
	analytics, store, notifier, clock = parts
	analytics.incident("app_started", "info", "app", "Application started")
	clock.now += 91 * 86400
	analytics.incident("app_started", "info", "app", "Application started")
	analytics.hourly()
	assert len(rows(store, "SELECT * FROM incidents")) == 1
	assert notifier.flushes == 1


def test_a_broken_store_never_raises_and_logs_once_per_minute(tmp_path, monkeypatch):
	blocker = tmp_path / "file"
	blocker.write_text("not a folder")
	clock = Clock()
	notifier = FakeNotifier()
	analytics = service.Analytics(AnalyticsStore(blocker / "analytics.sqlite"), notifier, clock=clock)
	warnings: list[tuple] = []
	monkeypatch.setattr(service.logger, "warning", lambda msg, *a, **k: warnings.append((msg, *a)))
	start = {"t": "start", "path": "/", "ref": "direct", "dev": "desktop"}
	analytics.handle_beacon(Beacon(VID, [start]))
	analytics.handle_beacon(Beacon(VID, [start]))
	analytics.server_step(VID, "search", "done")
	analytics.incident("server_error", "error", "/", "boom")
	analytics.hourly()
	methods = [w[1] for w in warnings]
	assert methods.count("handle_beacon") == 1
	assert "server_step" in methods and "incident" in methods and "hourly" in methods
	assert all("boom" not in str(w) for w in warnings)
	assert notifier.incidents, "the notification still goes out when the database is broken"
	assert notifier.flushes == 1, "the digest still goes out when the purge fails"
	clock.now += 61
	analytics.handle_beacon(Beacon(VID, [start]))
	assert [w[1] for w in warnings].count("handle_beacon") == 2


def test_from_env_uses_a_path_relative_to_the_cwd_and_touches_no_disk(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	analytics = service.Analytics.from_env()
	assert not (tmp_path / "analytics").exists()
	analytics.incident("app_started", "info", "app", "Application started")
	analytics.close()
	conn = sqlite3.connect(tmp_path / "analytics" / "analytics.sqlite")
	try:
		assert conn.execute("SELECT kind FROM incidents").fetchall() == [("app_started",)]
	finally:
		conn.close()


def test_get_analytics_is_lazy_and_replaceable(tmp_path, monkeypatch):
	monkeypatch.chdir(tmp_path)
	previous = service.get_analytics()
	try:
		service.set_analytics(None)
		created = service.get_analytics()
		assert isinstance(created, service.Analytics)
		assert service.get_analytics() is created
		assert not Path("analytics").exists()
	finally:
		service.set_analytics(previous)


def test_visit_id_of_accepts_only_32_hex():
	class FakeRequest:
		def __init__(self, value: str | None) -> None:
			self.headers = {} if value is None else {service.VISIT_HEADER: value}

	assert service.VISIT_HEADER == "X-Visit-Id"
	assert service.visit_id_of(FakeRequest(VID)) == VID
	assert service.visit_id_of(FakeRequest("A" * 32)) is None
	assert service.visit_id_of(FakeRequest("a" * 31)) is None
	assert service.visit_id_of(FakeRequest(None)) is None


def test_the_hourly_loop_also_runs_the_analytics_pass(monkeypatch):
	calls: list[str] = []
	monkeypatch.setattr(web_main, "cleanup_stale_sessions", lambda **kw: calls.append("sessions"))

	class Spy:
		def hourly(self) -> None:
			calls.append("analytics")

	monkeypatch.setattr(web_main, "get_analytics", lambda: Spy())

	async def once() -> None:
		task = asyncio.create_task(web_main._purge_loop(interval=3600))
		await asyncio.sleep(0.2)
		task.cancel()

	asyncio.run(once())
	assert calls == ["sessions", "analytics"]


def test_events_of_an_unknown_visit_are_dropped(parts):
	analytics, store, _, _ = parts
	analytics.handle_beacon(
		Beacon(
			VID,
			[
				{"t": "view", "path": "/"},
				{"t": "beat", "path": "/", "ms": 5000},
				{"t": "step", "f": "help", "s": "opened"},
			],
		)
	)
	analytics.server_step(VID, "search", "done")
	assert rows(store, "SELECT COUNT(*) FROM page_views") == [(0,)]
	assert rows(store, "SELECT COUNT(*) FROM feature_events") == [(0,)]
	assert rows(store, "SELECT COUNT(*) FROM visits") == [(0,)]


def test_events_after_a_start_in_the_same_beacon_are_kept(parts):
	analytics, store, _, _ = parts
	start = {"t": "start", "path": "/", "ref": "direct", "dev": "desktop"}
	analytics.handle_beacon(Beacon(VID, [start, {"t": "step", "f": "help", "s": "opened"}]))
	analytics.handle_beacon(Beacon(VID, [{"t": "view", "path": "/help"}]))
	assert rows(store, "SELECT feature, step FROM feature_events") == [("help", "opened")]
	assert rows(store, "SELECT path FROM page_views") == [("/help",)]
