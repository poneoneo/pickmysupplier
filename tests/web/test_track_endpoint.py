"""Point d'entrée ``POST /t`` et incidents serveur (500, démarrage)."""

import asyncio
import json
import time

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from web import main as web_main
from web.analytics import routes as analytics_routes
from web.analytics import service
from web.analytics.store import AnalyticsStore
from web.rate_limit import SlidingWindowLimiter

VID = "b" * 32
START = {"t": "start", "path": "/explore", "ref": "google", "dev": "desktop"}
SAME_ORIGIN = {"Origin": "http://testserver"}


class FakeNotifier:
	def __init__(self) -> None:
		self.visits: list[tuple[str, str, str]] = []
		self.incidents: list[tuple[str, str, str, str]] = []

	def visit(self, landing: str, device: str, referrer: str) -> None:
		self.visits.append((landing, device, referrer))

	def incident(self, kind: str, severity: str, target: str, message: str) -> None:
		self.incidents.append((kind, severity, target, message))

	def flush_digest(self) -> None:
		pass


@pytest.fixture
def tracked(tmp_path, monkeypatch):
	"""Analytics on a temporary database with a fake notifier, and fresh limiters."""
	monkeypatch.setattr(analytics_routes, "visit_limiter", SlidingWindowLimiter(120, 60))
	monkeypatch.setattr(analytics_routes, "client_limiter", SlidingWindowLimiter(600, 60))
	monkeypatch.setattr(analytics_routes, "global_limiter", SlidingWindowLimiter(3000, 60))
	store = AnalyticsStore(tmp_path / "test-analytics" / "analytics.sqlite")
	notifier = FakeNotifier()
	previous = service.get_analytics()
	service.set_analytics(service.Analytics(store, notifier))
	yield store, notifier
	service.set_analytics(previous)
	store.close()


def rows(store: AnalyticsStore, sql: str) -> list[tuple]:
	conn = store.connect()
	try:
		return conn.execute(sql).fetchall()
	finally:
		conn.close()


def send(client: TestClient, events: list[dict], headers: dict | None = None, visit_id: str = VID):
	return client.post(
		"/t",
		content=json.dumps({"v": visit_id, "e": events}),
		headers={"Content-Type": "text/plain", **SAME_ORIGIN, **(headers or {})},
	)


def test_valid_beacon_is_stored_and_notified(client, tracked):
	store, notifier = tracked
	response = send(client, [START, {"t": "view", "path": "/explore"}])
	assert response.status_code == 204
	assert response.content == b""
	assert rows(store, "SELECT id, landing, referrer FROM visits") == [(VID, "/explore", "google")]
	assert notifier.visits == [("/explore", "desktop", "google")]


def test_same_origin_fetch_header_is_accepted_without_origin(client, tracked):
	store, _ = tracked
	response = client.post(
		"/t", content=json.dumps({"v": VID, "e": [START]}), headers={"Sec-Fetch-Site": "same-origin"}
	)
	assert response.status_code == 204
	assert len(rows(store, "SELECT * FROM visits")) == 1


@pytest.mark.parametrize(
	"headers",
	[
		{"Origin": "https://evil.example"},
		{"Origin": "null"},
		{"Origin": "http://testserver.evil.example"},
		{"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
	],
)
def test_foreign_origin_is_ignored(client, tracked, headers):
	store, notifier = tracked
	response = client.post("/t", content=json.dumps({"v": VID, "e": [START]}), headers=headers)
	assert response.status_code == 204
	assert rows(store, "SELECT * FROM visits") == []
	assert notifier.visits == []


def test_no_origin_and_no_fetch_site_is_ignored(client, tracked):
	store, _ = tracked
	response = client.post("/t", content=json.dumps({"v": VID, "e": [START]}))
	assert response.status_code == 204
	assert rows(store, "SELECT * FROM visits") == []


def test_bots_are_ignored(client, tracked):
	store, notifier = tracked
	assert send(client, [START], {"User-Agent": "Googlebot/2.1"}).status_code == 204
	assert rows(store, "SELECT * FROM visits") == []
	assert notifier.visits == []


@pytest.mark.parametrize("headers", [{"DNT": "1"}, {"Sec-GPC": "1"}])
def test_dnt_and_gpc_browsers_are_measured(client, tracked, headers):
	store, notifier = tracked
	assert send(client, [START], headers).status_code == 204
	assert len(rows(store, "SELECT * FROM visits")) == 1
	assert len(notifier.visits) == 1


def test_admin_session_is_not_tracked(app, client, tracked, monkeypatch):
	from web.admin import auth
	from web.admin.passwords import hash_password

	store, _ = tracked
	encoded = hash_password("probe password 123")
	monkeypatch.setenv("ADMIN_PASSWORD_HASH", encoded)

	@app.get("/_admin-probe")
	def _admin_probe(request: Request, age: float = 0) -> dict:
		auth._grant_admin(request, encoded)
		request.session["admin_at"] = time.time() - age
		return {"ok": True}

	client.get("/_admin-probe")
	send(client, [START])
	assert rows(store, "SELECT * FROM visits") == []

	client.get("/_admin-probe", params={"age": 13 * 3600})
	send(client, [START])
	assert len(rows(store, "SELECT * FROM visits")) == 1, "an expired admin login no longer hides the visit"


def test_the_121st_event_of_a_visit_in_a_minute_is_ignored(client, tracked):
	store, _ = tracked
	store.start_visit(VID, "/", "direct", "desktop")
	store.start_visit("c" * 32, "/", "direct", "desktop")
	step = {"t": "step", "f": "help", "s": "opened"}
	for _ in range(6):
		assert send(client, [step] * 20).status_code == 204
	assert send(client, [step]).status_code == 204
	assert rows(store, "SELECT COUNT(*) FROM feature_events") == [(120,)]
	assert send(client, [step], visit_id="c" * 32).status_code == 204
	assert rows(store, "SELECT COUNT(*) FROM feature_events") == [(121,)], "another visit has its own quota"
	assert rows(store, "SELECT kind, severity, target FROM incidents") == [("rate_limited", "info", "/t")]


def test_client_limit_spans_visits(client, tracked, monkeypatch):
	store, _ = tracked
	monkeypatch.setattr(analytics_routes, "client_limiter", SlidingWindowLimiter(3, 60))
	store.start_visit("1" * 32, "/", "direct", "desktop")
	store.start_visit("2" * 32, "/", "direct", "desktop")
	step = {"t": "step", "f": "help", "s": "opened"}
	send(client, [step, step], visit_id="1" * 32)
	send(client, [step, step], visit_id="2" * 32)
	assert rows(store, "SELECT COUNT(*) FROM feature_events") == [(3,)]


def test_global_budget_caps_writes_across_visits_and_clients(client, tracked, monkeypatch):
	store, _ = tracked
	monkeypatch.setattr(analytics_routes, "global_limiter", SlidingWindowLimiter(5, 60))
	clients = iter(range(1000))
	monkeypatch.setattr(analytics_routes, "client_key", lambda host: f"198.51.100.{next(clients)}")
	for n in range(10):
		visit_id = f"{n:032x}"
		assert send(client, [START, {"t": "view", "path": "/explore"}], visit_id=visit_id).status_code == 204
	assert rows(store, "SELECT COUNT(*) FROM visits") == [(3,)]
	assert rows(store, "SELECT COUNT(*) FROM page_views") == [(2,)]
	assert len(analytics_routes.visit_limiter._hits) == 3, "a full global budget is checked before any other key"
	assert len(analytics_routes.client_limiter._hits) == 3


def test_global_budget_is_3000_events_a_minute():
	assert analytics_routes.EVENTS_PER_MINUTE_OVERALL == 3000
	assert analytics_routes.global_limiter.limit == 3000
	assert analytics_routes.global_limiter.window_seconds == 60


def test_events_of_an_unknown_visit_are_not_stored(client, tracked):
	store, _ = tracked
	orphans = [
		{"t": "view", "path": "/explore"},
		{"t": "beat", "path": "/explore", "ms": 5000},
		{"t": "step", "f": "help", "s": "opened"},
	]
	assert send(client, orphans, visit_id="e" * 32).status_code == 204
	assert rows(store, "SELECT COUNT(*) FROM page_views") == [(0,)]
	assert rows(store, "SELECT COUNT(*) FROM feature_events") == [(0,)]
	assert rows(store, "SELECT COUNT(*) FROM visits") == [(0,)]


def test_shutdown_closes_the_analytics_store(app, tracked, monkeypatch):
	closed: list[int] = []
	monkeypatch.setattr(service.get_analytics(), "close", lambda: closed.append(1))
	with TestClient(app):
		assert closed == []
	assert closed == [1]


def test_shutdown_survives_a_failing_close(app, tracked, monkeypatch):
	def broken() -> None:
		raise RuntimeError("disk gone")

	monkeypatch.setattr(service.get_analytics(), "close", broken)
	with TestClient(app):
		pass


def test_oversized_or_invalid_body_is_ignored(client, tracked):
	store, _ = tracked
	big = client.post(
		"/t", content=json.dumps({"v": VID, "e": [START], "pad": "x" * 5000}), headers=SAME_ORIGIN
	)
	bad = client.post("/t", content=b"{not json", headers=SAME_ORIGIN)
	assert big.status_code == 204 and bad.status_code == 204
	assert rows(store, "SELECT * FROM visits") == []


def test_unhandled_error_returns_500_and_records_an_incident(app, tracked):
	store, notifier = tracked

	@app.get("/_boom")
	def _boom() -> dict:
		raise RuntimeError("secret detail sk_live_123")

	client = TestClient(app, raise_server_exceptions=False)
	response = client.get("/_boom?keywords=private")
	assert response.status_code == 500
	assert response.text == "Internal Server Error"
	assert "secret" not in response.text
	[(kind, severity, target, message)] = rows(store, "SELECT kind, severity, target, message FROM incidents")
	assert (kind, severity, target) == ("server_error", "error", "/_boom")
	assert "secret" not in message and "private" not in message
	assert notifier.incidents and notifier.incidents[0][:3] == ("server_error", "error", "/_boom")


def test_not_found_is_not_an_incident(client, tracked):
	store, _ = tracked
	assert client.get("/no-such-page").status_code == 404
	assert rows(store, "SELECT * FROM incidents") == []


def test_startup_records_app_started(app, tracked):
	store, notifier = tracked
	with TestClient(app):
		pass
	assert rows(store, "SELECT kind, severity FROM incidents") == [("app_started", "info")]
	assert notifier.incidents == [("app_started", "info", "app", "Application started")]


def test_broken_database_never_breaks_the_site(app, tmp_path, monkeypatch):
	monkeypatch.setattr(analytics_routes, "visit_limiter", SlidingWindowLimiter(120, 60))
	monkeypatch.setattr(analytics_routes, "client_limiter", SlidingWindowLimiter(600, 60))
	monkeypatch.setattr(analytics_routes, "global_limiter", SlidingWindowLimiter(3000, 60))
	blocker = tmp_path / "blocker"
	blocker.write_text("a file, not a folder")
	previous = service.get_analytics()
	service.set_analytics(service.Analytics(AnalyticsStore(blocker / "analytics.sqlite"), FakeNotifier()))
	try:
		with TestClient(app) as client:
			assert client.get("/").status_code == 200
			assert send(client, [START, {"t": "view", "path": "/"}]).status_code == 204
	finally:
		service.set_analytics(previous)


def call_asgi(app, messages: list[dict], headers: dict[str, str]) -> tuple[int, int]:
	"""Send ``POST /t`` straight to the ASGI app, feeding the body message by message.

	:return: response status and how many times the app asked for a body message
	"""
	pending = list(messages)
	asked: list[int] = []
	sent: list[dict] = []

	async def receive() -> dict:
		asked.append(1)
		return pending.pop(0) if pending else {"type": "http.disconnect"}

	async def send(message: dict) -> None:
		sent.append(message)

	scope = {
		"type": "http",
		"asgi": {"version": "3.0"},
		"http_version": "1.1",
		"method": "POST",
		"scheme": "http",
		"path": "/t",
		"raw_path": b"/t",
		"root_path": "",
		"query_string": b"",
		"headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
		"client": ("127.0.0.1", 50000),
		"server": ("testserver", 80),
	}
	asyncio.run(app(scope, receive, send))
	status = next(m["status"] for m in sent if m["type"] == "http.response.start")
	return status, len(asked)


ASGI_HEADERS = {"host": "testserver", "origin": "http://testserver", "user-agent": "Mozilla/5.0"}


def test_chunked_body_over_the_cap_is_not_read_to_the_end(app, tracked):
	store, _ = tracked
	chunks = [{"type": "http.request", "body": b"x" * 1000, "more_body": True} for _ in range(20)]
	status, asked = call_asgi(app, chunks, ASGI_HEADERS)
	assert status == 204
	assert asked == 5, "reading stops as soon as the body passes 4096 bytes"
	assert rows(store, "SELECT * FROM visits") == []


def test_content_length_over_the_cap_is_refused_before_reading(app, tracked):
	store, _ = tracked
	body = json.dumps({"v": VID, "e": [START]}).encode()
	status, asked = call_asgi(
		app,
		[{"type": "http.request", "body": body, "more_body": False}],
		{**ASGI_HEADERS, "content-length": "5000"},
	)
	assert status == 204
	assert asked == 0
	assert rows(store, "SELECT * FROM visits") == []


def test_client_disconnect_mid_body_is_silent(app, tracked):
	store, notifier = tracked
	messages = [{"type": "http.request", "body": b'{"v": "', "more_body": True}, {"type": "http.disconnect"}]
	status, _ = call_asgi(app, messages, ASGI_HEADERS)
	assert status == 204
	assert rows(store, "SELECT * FROM incidents") == []
	assert notifier.incidents == []


def test_client_disconnect_elsewhere_is_not_an_incident(app, tracked):
	store, notifier = tracked

	@app.get("/_gone")
	def _gone() -> dict:
		raise ClientDisconnect()

	client = TestClient(app, raise_server_exceptions=False)
	assert client.get("/_gone").status_code == 400
	response = web_main._record_server_error(None, ClientDisconnect())
	assert response.status_code == 400
	assert rows(store, "SELECT * FROM incidents") == []
	assert notifier.incidents == []


def test_server_error_target_is_the_route_template(app, tracked):
	store, notifier = tracked

	@app.get("/_boom/{item}")
	def _boom_item(item: str) -> dict:
		raise RuntimeError("boom")

	client = TestClient(app, raise_server_exceptions=False)
	assert client.get("/_boom/visitor-chosen-text").status_code == 500
	assert client.get("/_boom/other-text").status_code == 500
	assert rows(store, "SELECT target, fingerprint FROM incidents") == [
		("/_boom/{item}", "server_error:/_boom/{item}")
	], "one row per route per minute, never the client's path parameter"
	assert [i[2] for i in notifier.incidents] == ["/_boom/{item}", "/_boom/{item}"]


@pytest.mark.parametrize(
	("method", "path", "status"),
	[("GET", "/t", 405), ("GET", "/_typed/not-a-number", 422), ("GET", "/no-such-page", 404)],
)
def test_client_errors_keep_their_status_and_are_not_incidents(app, tracked, method, path, status):
	store, _ = tracked

	@app.get("/_typed/{n}")
	def _typed(n: int) -> dict:
		return {"n": n}

	client = TestClient(app, raise_server_exceptions=False)
	assert client.request(method, path).status_code == status
	assert rows(store, "SELECT * FROM incidents") == []
