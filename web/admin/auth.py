"""Owner-only sign-in for ``/admin``: one scrypt-hashed password, attempt limit, 12 h session.

``ADMIN_PASSWORD_HASH`` is read at request time. Unset, empty or malformed, every
``/admin*`` path answers 404 like an unknown page. A login sets
``request.session["admin_at"]`` (a float timestamp) in the signed session
cookie; logout removes only that key, so the visitor's ``sid`` (stored
ScrapingBee key, CSRF token) is kept.
"""

import asyncio
import os
import threading
import time
from collections.abc import Callable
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

_now: Callable[[], float] = time.time
login_limiter = SlidingWindowLimiter(LOGIN_ATTEMPTS, LOGIN_WINDOW_SECONDS)
_attempt_lock = threading.Lock()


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


def is_admin(request: Request) -> bool:
	"""Whether the session carries an admin login younger than ``ADMIN_SESSION_HOURS``.

	:param request: current request
	:type request: Request
	:return: ``True`` for a valid admin session
	:rtype: bool
	"""
	admin_at = request.session.get("admin_at")
	if isinstance(admin_at, bool) or not isinstance(admin_at, int | float):
		return False
	return 0 <= _now() - admin_at < ADMIN_SESSION_HOURS * 3600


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
	window, the password is not even checked.

	:param key: ``client_key`` of the caller (memory only)
	:type key: str
	:param password: typed password
	:type password: str
	:param encoded: configured hash
	:type encoded: str
	:return: ``"ok"``, ``"wrong"`` or ``"limited"``
	:rtype: str
	"""
	with _attempt_lock:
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
		request.session["admin_at"] = _now()
		return RedirectResponse("/admin", status_code=303)
	if outcome == "limited":
		await asyncio.to_thread(
			get_analytics().incident, "rate_limited", "info", "/admin/login", "Admin login attempt limit reached"
		)
		return _login_page(request, error=TOO_MANY_ATTEMPTS, status_code=429)
	return _login_page(request, error=WRONG_PASSWORD, status_code=401)


@router.post("/admin/logout", dependencies=[Depends(require_csrf)])
def logout(request: Request) -> Response:
	"""Sign out: remove the admin flag only, keep the visitor's session.

	:param request: current request
	:type request: Request
	:return: redirect to the login page
	:rtype: Response
	"""
	request.session.pop("admin_at", None)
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
