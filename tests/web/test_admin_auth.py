"""Connexion admin : hachage scrypt, routes /admin, limite de tentatives, commande de hachage."""

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from loguru import logger

from web.admin import auth
from web.admin.passwords import hash_password, verify_password
from web.analytics import service
from web.analytics.store import AnalyticsStore
from web.rate_limit import SlidingWindowLimiter

PASSWORD = "correct horse battery"
WRONG = "not the password"
VID = "d" * 32


@pytest.fixture(scope="module")
def encoded() -> str:
	"""One real scrypt hash for the whole module (~50 ms)."""
	return hash_password(PASSWORD)


@pytest.fixture(autouse=True)
def fresh_login_limiter(monkeypatch):
	"""Every test starts with an empty attempt counter and no remembered bad hash."""
	monkeypatch.setattr(auth, "login_limiter", SlidingWindowLimiter(auth.LOGIN_ATTEMPTS, auth.LOGIN_WINDOW_SECONDS))
	auth._well_formed.cache_clear()
	yield
	auth._well_formed.cache_clear()


@pytest.fixture
def configured(monkeypatch, encoded):
	"""``ADMIN_PASSWORD_HASH`` set to the module's hash."""
	monkeypatch.setenv("ADMIN_PASSWORD_HASH", encoded)
	return encoded


@pytest.fixture
def store(tmp_path):
	"""Analytics on a temporary database the test can read."""
	from web.analytics.notify import Notifier

	analytics_store = AnalyticsStore(tmp_path / "admin-analytics" / "analytics.sqlite")
	previous = service.get_analytics()
	service.set_analytics(service.Analytics(analytics_store, Notifier(topic=None)))
	yield analytics_store
	service.set_analytics(previous)
	analytics_store.close()


def all_cells(analytics_store: AnalyticsStore) -> list[str]:
	"""Every value of every table, as text."""
	conn = analytics_store.connect()
	try:
		tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
		return [str(cell) for table in tables for row in conn.execute(f"SELECT * FROM {table}") for cell in row]
	finally:
		conn.close()


def login(client, password: str = PASSWORD, csrf: str | None = None):
	data = {"password": password}
	data["csrf_token"] = client.csrf if csrf is None else csrf
	return client.post("/admin/login", data=data, follow_redirects=False)


# --- Hachage ---------------------------------------------------------------


def test_hash_round_trip_and_wrong_password(encoded):
	assert encoded.startswith("scrypt$16384$8$1$")
	assert len(encoded.split("$")) == 6
	assert verify_password(PASSWORD, encoded) is True
	assert verify_password(WRONG, encoded) is False
	assert hash_password(PASSWORD) != encoded, "a fresh random salt each time"


@pytest.mark.parametrize(
	"garbage",
	[
		"",
		"garbage",
		"scrypt$16384$8$1$",
		"scrypt$abc$8$1$AAAA$AAAA",
		"scrypt$16384$8$1$!!not-b64!!$AAAA",
		"bcrypt$16384$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAA",
		"scrypt$3$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAA",
		"scrypt$1073741824$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAA",
		None,
		12345,
	],
)
def test_verify_password_on_garbage_is_false(garbage):
	assert verify_password(PASSWORD, garbage) is False


def test_verify_password_with_non_text_password(encoded):
	assert verify_password(None, encoded) is False
	assert verify_password(b"bytes", encoded) is False


# --- 404 tant que rien n'est configuré -------------------------------------


@pytest.mark.parametrize("path", ["/admin", "/admin/login"])
def test_admin_is_404_without_hash(client, monkeypatch, path):
	monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
	response = client.get(path, follow_redirects=False)
	unknown = client.get("/no-such-page", follow_redirects=False)
	assert response.status_code == 404
	assert response.json() == unknown.json()


def test_admin_post_is_404_without_hash(client, monkeypatch):
	monkeypatch.setenv("ADMIN_PASSWORD_HASH", "")
	assert login(client).status_code == 404
	assert login(client, csrf="").status_code == 404, "404 before the CSRF check"
	assert client.post("/admin/logout", data={"csrf_token": client.csrf}, follow_redirects=False).status_code == 404


def test_malformed_hash_is_404_and_warns_once_without_the_value(client, monkeypatch):
	bad = "scrypt$16384$8$1$SECRETSALT$SECRETHASH"
	monkeypatch.setenv("ADMIN_PASSWORD_HASH", bad)
	messages: list[str] = []
	sink = logger.add(lambda m: messages.append(str(m)), level="DEBUG")
	try:
		assert client.get("/admin", follow_redirects=False).status_code == 404
		assert client.get("/admin/login", follow_redirects=False).status_code == 404
		assert login(client).status_code == 404
	finally:
		logger.remove(sink)
	warnings = [m for m in messages if "ADMIN_PASSWORD_HASH" in m]
	assert len(warnings) == 1
	assert "SECRET" not in "".join(messages)


# --- Connexion -------------------------------------------------------------


def test_admin_redirects_to_login_when_signed_out(client, configured):
	response = client.get("/admin", follow_redirects=False)
	assert response.status_code == 303
	assert response.headers["location"] == "/admin/login"


def test_login_page(client, configured):
	response = client.get("/admin/login")
	assert response.status_code == 200
	assert '<meta name="robots" content="noindex">' in response.text
	assert 'type="password"' in response.text
	assert "track.js" not in response.text


def test_right_password_signs_in(client, configured):
	response = login(client)
	assert response.status_code == 303
	assert response.headers["location"] == "/admin"
	page = client.get("/admin", follow_redirects=False)
	assert page.status_code == 200
	assert "track.js" not in page.text
	assert '<meta name="robots" content="noindex">' in page.text
	assert client.get("/admin/login", follow_redirects=False).headers["location"] == "/admin"


def test_wrong_password_is_generic_401(client, configured):
	response = login(client, WRONG)
	assert response.status_code == 401
	assert "Wrong password." in response.text
	assert WRONG not in response.text
	assert client.get("/admin", follow_redirects=False).status_code == 303


def test_login_keeps_the_visitor_session(client, configured):
	login(client)
	assert f'content="{client.csrf}"' in client.get("/help").text, "same sid, so the same CSRF token"


@pytest.mark.parametrize("csrf", ["", "0" * 64])
def test_login_without_csrf_is_403(client, configured, csrf):
	assert login(client, csrf=csrf).status_code == 403
	assert client.get("/admin", follow_redirects=False).status_code == 303


def test_logout_without_csrf_is_403(client, configured):
	login(client)
	assert client.post("/admin/logout", data={"csrf_token": "0" * 64}, follow_redirects=False).status_code == 403
	assert client.get("/admin", follow_redirects=False).status_code == 200


def test_logout_signs_out_but_keeps_the_session(client, configured):
	login(client)
	response = client.post("/admin/logout", data={"csrf_token": client.csrf}, follow_redirects=False)
	assert response.status_code == 303
	assert response.headers["location"] == "/admin/login"
	assert client.get("/admin", follow_redirects=False).status_code == 303
	assert login(client).status_code == 303, "the CSRF token is still valid after logout"


def test_login_expires_after_12_hours(client, configured, monkeypatch):
	login(client)
	assert client.get("/admin", follow_redirects=False).status_code == 200
	real = time.time
	monkeypatch.setattr(auth, "_now", lambda: real() + 12 * 3600 + 60)
	response = client.get("/admin", follow_redirects=False)
	assert response.status_code == 303
	assert response.headers["location"] == "/admin/login"


# --- Limite de tentatives --------------------------------------------------


def test_sixth_attempt_is_refused_even_with_the_right_password(client, configured, store):
	for _ in range(5):
		assert login(client, WRONG).status_code == 401
	refused = login(client, PASSWORD)
	assert refused.status_code == 429
	assert "Too many attempts" in refused.text
	assert client.get("/admin", follow_redirects=False).status_code == 303
	conn = store.connect()
	try:
		incidents = conn.execute("SELECT kind, severity, target FROM incidents").fetchall()
	finally:
		conn.close()
	assert incidents == [("rate_limited", "info", "/admin/login")]
	cells = "\n".join(all_cells(store))
	assert PASSWORD not in cells
	assert WRONG not in cells


def test_a_success_does_not_reset_the_window(client, configured):
	for _ in range(4):
		login(client, WRONG)
	assert login(client).status_code == 303
	assert login(client, WRONG).status_code == 401
	assert login(client).status_code == 429


def test_successes_alone_are_not_limited(client, configured):
	for _ in range(7):
		assert login(client).status_code == 303


# --- En-têtes --------------------------------------------------------------


def test_admin_responses_are_no_store_and_noindex(client, configured):
	responses = [
		client.get("/admin", follow_redirects=False),
		client.get("/admin/login"),
		login(client, WRONG),
		login(client, csrf=""),
		login(client),
		client.get("/admin", follow_redirects=False),
		client.post("/admin/logout", data={"csrf_token": client.csrf}, follow_redirects=False),
	]
	for response in responses:
		assert response.headers["cache-control"] == "no-store", response.status_code
		assert response.headers["x-robots-tag"] == "noindex", response.status_code


def test_other_pages_are_untouched(client, configured):
	response = client.get("/help")
	assert "x-robots-tag" not in response.headers
	assert response.headers.get("cache-control") != "no-store"


# --- /t ignore l'admin connecté ---------------------------------------------


def test_beacons_from_a_signed_in_admin_are_ignored(client, configured, store):
	start = {"t": "start", "path": "/explore", "ref": "google", "dev": "desktop"}
	body = json.dumps({"v": VID, "e": [start]})
	login(client)
	client.post("/t", content=body, headers={"Origin": "http://testserver"})
	conn = store.connect()
	try:
		assert conn.execute("SELECT COUNT(*) FROM visits").fetchone() == (0,)
	finally:
		conn.close()
	client.post("/admin/logout", data={"csrf_token": client.csrf})
	client.post("/t", content=body, headers={"Origin": "http://testserver"})
	conn = store.connect()
	try:
		assert conn.execute("SELECT COUNT(*) FROM visits").fetchone() == (1,)
	finally:
		conn.close()


# --- Commande python -m web.admin_password ----------------------------------


def _fake_getpass(answers: list[str]):
	it = iter(answers)
	return lambda prompt="": next(it)


def test_command_refuses_a_short_password(monkeypatch, capsys):
	from web import admin_password

	monkeypatch.setattr(admin_password.getpass, "getpass", _fake_getpass(["8chars!!", "8chars!!"]))
	assert admin_password.main() == 1
	out, err = capsys.readouterr()
	assert out == ""
	assert "12" in err


def test_command_refuses_a_mismatch(monkeypatch, capsys):
	from web import admin_password

	monkeypatch.setattr(admin_password.getpass, "getpass", _fake_getpass([PASSWORD, PASSWORD + "x"]))
	assert admin_password.main() == 1
	out, err = capsys.readouterr()
	assert out == ""
	assert "match" in err


def test_command_prints_a_verifiable_hash_line(monkeypatch, capsys):
	from web import admin_password

	monkeypatch.setattr(admin_password.getpass, "getpass", _fake_getpass([PASSWORD, PASSWORD]))
	assert admin_password.main() == 0
	out, err = capsys.readouterr()
	line = out.strip()
	assert line.startswith("ADMIN_PASSWORD_HASH='scrypt$16384$8$1$") and line.endswith("'")
	assert verify_password(PASSWORD, line.split("=", 1)[1].strip("'"))
	assert PASSWORD not in out + err


def test_quoted_hash_in_the_environment_is_accepted(client, monkeypatch, encoded):
	monkeypatch.setenv("ADMIN_PASSWORD_HASH", f"'{encoded}'")
	assert login(client).status_code == 303


def test_command_does_not_import_the_web_app():
	code = (
		"import sys, web.admin_password; "
		"loaded = [m for m in ('web.main', 'fastapi', 'web.admin.auth') if m in sys.modules]; "
		"print(loaded)"
	)
	root = Path(__file__).resolve().parents[2]
	result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=root)
	assert result.stdout.strip() == "[]"
