"""Owner-only sign-in for ``/admin``: one scrypt-hashed password, attempt limit, 12 h session.

``ADMIN_PASSWORD_HASH`` is read at request time. Unset, empty or malformed, every
``/admin*`` path answers 404 like an unknown page. A login sets three keys in
the signed (not encrypted) session cookie: ``admin_at`` (float timestamp),
``admin_v`` (an HMAC of the configured hash under the session secret, never
any part of the hash) and ``admin_id`` (a random id also kept in server
memory). Changing the hash, logging out or restarting the server therefore
revokes the login, even for a copied cookie. Logout removes only these keys,
so the visitor's ``sid`` (stored ScrapingBee key, CSRF token) is kept.
"""

import asyncio
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.routing import APIRoute
from loguru import logger

from web.admin.passwords import MAX_PASSWORD_CHARS, hash_password, parse_encoded, verify_password
from web.analytics.service import get_analytics
from web.rate_limit import SlidingWindowLimiter, client_key
from web.rendering import render
from web.sessions import require_csrf

__all__ = [
	"ADMIN_HEADERS",
	"ADMIN_SESSION_HOURS",
	"LOGIN_ATTEMPTS",
	"LOGIN_WINDOW_SECONDS",
	"AdminRoute",
	"hash_password",
	"is_admin",
	"require_admin",
	"router",
	"verify_password",
]

ADMIN_SESSION_HOURS = 12
LOGIN_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 900

ADMIN_HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
WRONG_PASSWORD = "Wrong password."
TOO_MANY_ATTEMPTS = "Too many attempts. Try again in 15 minutes."

MAX_ACTIVE_LOGINS = 50

_now: Callable[[], float] = time.time
login_limiter = SlidingWindowLimiter(LOGIN_ATTEMPTS, LOGIN_WINDOW_SECONDS)
_PROCESS_SECRET = secrets.token_hex(32)


class ActiveLogins:
	"""Admin login ids currently valid, in server memory only. Thread-safe.

	Bounded to ``MAX_ACTIVE_LOGINS`` (the oldest is evicted); an id expires
	after ``ADMIN_SESSION_HOURS``. A restart empties it, signing the admin out.
	"""

	def __init__(self) -> None:
		self._ids: OrderedDict[str, float] = OrderedDict()
		self._lock = threading.Lock()

	def add(self, login_id: str) -> None:
		"""Register a new login id.

		:param login_id: random id stored in the admin's session
		:type login_id: str
		:return: None
		:rtype: None
		"""
		with self._lock:
			self._ids[login_id] = _now()
			while len(self._ids) > MAX_ACTIVE_LOGINS:
				self._ids.popitem(last=False)

	def is_active(self, login_id: str) -> bool:
		"""Whether ``login_id`` is registered and younger than ``ADMIN_SESSION_HOURS``.

		:param login_id: id read from the session
		:type login_id: str
		:return: whether the login is still valid
		:rtype: bool
		"""
		with self._lock:
			started = self._ids.get(login_id)
			if started is None:
				return False
			if not 0 <= _now() - started < ADMIN_SESSION_HOURS * 3600:
				del self._ids[login_id]
				return False
			return True

	def discard(self, login_id: object) -> None:
		"""Forget a login id (logout); unknown or non-text ids are ignored.

		:param login_id: id read from the session
		:type login_id: object
		:return: None
		:rtype: None
		"""
		if isinstance(login_id, str):
			with self._lock:
				self._ids.pop(login_id, None)


active_logins = ActiveLogins()

_client_locks: dict[str, list] = {}
_client_locks_guard = threading.Lock()


@contextmanager
def _client_lock(key: str) -> Iterator[None]:
	"""Hold the lock of one client; other clients never wait on it.

	An entry lives only while someone uses it, so the dictionary stays small.

	:param key: ``client_key`` of the caller
	:type key: str
	:return: context manager holding the lock
	:rtype: Iterator[None]
	"""
	with _client_locks_guard:
		entry = _client_locks.get(key)
		if entry is None:
			entry = _client_locks[key] = [threading.Lock(), 0]
		entry[1] += 1
	try:
		with entry[0]:
			yield
	finally:
		with _client_locks_guard:
			entry[1] -= 1
			if entry[1] == 0:
				del _client_locks[key]


@lru_cache(maxsize=8)
def _hash_tag(secret: str, encoded: str) -> str:
	"""HMAC of the configured hash, stored in the session to bind the login to it.

	Cached per value: :func:`is_admin` runs on every ``/t`` beacon.

	:param secret: session signing secret
	:type secret: str
	:param encoded: configured ``ADMIN_PASSWORD_HASH``
	:type encoded: str
	:return: first 16 hex characters of the HMAC-SHA256
	:rtype: str
	"""
	return hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()[:16]


def _secret(request: Request) -> str:
	"""The app's session secret, else a per-process one.

	:param request: current request
	:type request: Request
	:return: secret used for ``admin_v``
	:rtype: str
	"""
	secret = getattr(request.app.state, "secret_key", None)
	return secret if isinstance(secret, str) and secret else _PROCESS_SECRET


@lru_cache(maxsize=8)
def _well_formed(encoded: str) -> bool:
	"""Whether a configured hash can be used; warns once per distinct bad value.

	The value itself is never logged.

	:param encoded: non-empty ``ADMIN_PASSWORD_HASH`` value
	:type encoded: str
	:return: whether it parses
	:rtype: bool
	"""
	if parse_encoded(encoded) is not None:
		return True
	logger.warning("ADMIN_PASSWORD_HASH is malformed: /admin stays disabled (run python -m web.admin_password)")
	return False


def configured_hash() -> str | None:
	"""The usable ``ADMIN_PASSWORD_HASH`` value, or ``None`` when admin is disabled.

	Surrounding whitespace and one pair of matching quotes are ignored (the
	command prints the value single-quoted for ``.env`` files).

	:return: the encoded hash, or ``None`` if unset, empty or malformed
	:rtype: str | None
	"""
	raw = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()
	if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
		raw = raw[1:-1].strip()
	if not raw:
		return None
	return raw if _well_formed(raw) else None


def _grant_admin(request: Request, encoded: str) -> None:
	"""Mark the session as signed in for the configured hash.

	:param request: current request
	:type request: Request
	:param encoded: configured ``ADMIN_PASSWORD_HASH``
	:type encoded: str
	:return: None
	:rtype: None
	"""
	login_id = secrets.token_urlsafe(16)
	active_logins.add(login_id)
	request.session["admin_at"] = _now()
	request.session["admin_v"] = _hash_tag(_secret(request), encoded)
	request.session["admin_id"] = login_id


def is_admin(request: Request) -> bool:
	"""Whether the session carries a valid admin login.

	Valid means: younger than ``ADMIN_SESSION_HOURS``, made with the hash
	configured now, and its id still active in this process.

	:param request: current request
	:type request: Request
	:return: ``True`` for a valid admin session
	:rtype: bool
	"""
	admin_at = request.session.get("admin_at")
	if isinstance(admin_at, bool) or not isinstance(admin_at, int | float):
		return False
	if not 0 <= _now() - admin_at < ADMIN_SESSION_HOURS * 3600:
		return False
	tag = request.session.get("admin_v")
	login_id = request.session.get("admin_id")
	if not isinstance(tag, str) or not isinstance(login_id, str):
		return False
	encoded = configured_hash()
	if encoded is None:
		return False
	expected = _hash_tag(_secret(request), encoded)
	if not hmac.compare_digest(tag.encode(), expected.encode()):
		return False
	return active_logins.is_active(login_id)


def _not_found() -> HTTPException:
	"""The same 404 as an unknown path.

	:return: exception to raise
	:rtype: HTTPException
	"""
	return HTTPException(status_code=404, detail="Not Found")


def admin_enabled() -> None:
	"""Dependency: 404 unless ``ADMIN_PASSWORD_HASH`` is set and well formed.

	:return: None
	:rtype: None
	"""
	if configured_hash() is None:
		raise _not_found()


def require_admin(request: Request) -> None:
	"""Dependency: 404 if admin is disabled, 303 to ``/admin/login`` if not signed in.

	:param request: current request
	:type request: Request
	:return: None
	:rtype: None
	"""
	admin_enabled()
	if not is_admin(request):
		raise HTTPException(status_code=303, headers={"Location": "/admin/login", **ADMIN_HEADERS})


class AdminRoute(APIRoute):
	"""Route class adding ``Cache-Control: no-store`` and ``X-Robots-Tag: noindex``.

	Applied to the responses and the HTTP errors of the route (redirects, 401,
	403, 429), except a 404, which must look like any unknown path.
	"""

	def get_route_handler(self) -> Callable:
		"""Wrap the default handler to add the admin headers.

		:return: request handler
		:rtype: Callable
		"""
		handler = super().get_route_handler()

		async def admin_handler(request: Request) -> Response:
			try:
				response = await handler(request)
			except HTTPException as exc:
				if exc.status_code != 404:
					exc.headers = {**(exc.headers or {}), **ADMIN_HEADERS}
				raise
			response.headers.update(ADMIN_HEADERS)
			return response

		return admin_handler


router = APIRouter(route_class=AdminRoute, dependencies=[Depends(admin_enabled)])


def _login_page(request: Request, *, error: str = "", status_code: int = 200, signed_in: bool = False) -> HTMLResponse:
	"""Render the login page (or, signed in, the placeholder admin page).

	:param request: current request
	:type request: Request
	:param error: generic message to show, empty for none
	:type error: str
	:param status_code: HTTP status
	:type status_code: int
	:param signed_in: show the signed-in placeholder instead of the form
	:type signed_in: bool
	:return: rendered page
	:rtype: HTMLResponse
	"""
	response = render(request, "admin_login.html", error=error, signed_in=signed_in, no_tracking=True)
	response.status_code = status_code
	return response


def _attempt(key: str, password: str, encoded: str) -> str:
	"""Check one login attempt under the attempt limit, atomically.

	Only failures are counted; once ``LOGIN_ATTEMPTS`` failures are in the
	window, the password is not even checked. The sequence is atomic per
	client; different clients do not wait on each other.

	:param key: ``client_key`` of the caller (memory only)
	:type key: str
	:param password: typed password
	:type password: str
	:param encoded: configured hash
	:type encoded: str
	:return: ``"ok"``, ``"wrong"`` or ``"limited"``
	:rtype: str
	"""
	with _client_lock(key):
		if not login_limiter.has_room(key):
			return "limited"
		if verify_password(password, encoded):
			return "ok"
		login_limiter.record(key)
		return "wrong"


@router.get("/admin/login", response_class=HTMLResponse)
def login_page(request: Request) -> Response:
	"""Login form; an already signed-in admin goes straight to ``/admin``.

	:param request: current request
	:type request: Request
	:return: login page or redirect
	:rtype: Response
	"""
	if is_admin(request):
		return RedirectResponse("/admin", status_code=303)
	return _login_page(request)


@router.post("/admin/login", dependencies=[Depends(require_csrf)])
async def login(request: Request) -> Response:
	"""Check the password; 303 to ``/admin`` on success, generic 401 / 429 otherwise.

	Neither the typed password nor the hash is ever logged or stored.

	:param request: current request
	:type request: Request
	:return: redirect or login page with a generic message
	:rtype: Response
	"""
	encoded = configured_hash()
	if encoded is None:
		raise _not_found()
	form = await request.form()
	value = form.get("password")
	password = value if isinstance(value, str) and len(value) <= MAX_PASSWORD_CHARS else ""
	key = client_key(request.client.host if request.client else None)
	outcome = await asyncio.to_thread(_attempt, key, password, encoded)
	if outcome == "ok":
		_grant_admin(request, encoded)
		return RedirectResponse("/admin", status_code=303)
	if outcome == "limited":
		await asyncio.to_thread(
			get_analytics().incident, "rate_limited", "info", "/admin/login", "Admin login attempt limit reached"
		)
		return _login_page(request, error=TOO_MANY_ATTEMPTS, status_code=429)
	return _login_page(request, error=WRONG_PASSWORD, status_code=401)


@router.post("/admin/logout", dependencies=[Depends(require_csrf)])
def logout(request: Request) -> Response:
	"""Sign out: revoke the login id and remove the admin keys, keep the visitor's session.

	A copy of the cookie taken before the logout is no longer admin either.

	:param request: current request
	:type request: Request
	:return: redirect to the login page
	:rtype: Response
	"""
	active_logins.discard(request.session.get("admin_id"))
	for key in ("admin_at", "admin_v", "admin_id"):
		request.session.pop(key, None)
	return RedirectResponse("/admin/login", status_code=303)


@router.get("/admin", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def admin_home(request: Request) -> Response:
	"""Placeholder admin page (the dashboard comes later).

	:param request: current request
	:type request: Request
	:return: rendered page
	:rtype: Response
	"""
	return _login_page(request, signed_in=True)
