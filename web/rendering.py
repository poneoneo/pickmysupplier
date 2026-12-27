"""Template rendering shared by the app factory and every router."""

import hashlib
from functools import lru_cache
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from web.sessions import csrf_token

BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@lru_cache(maxsize=64)
def static_url(path: str) -> str:
	"""URL of a file under `web/static/`, with a content-hash version suffix.

	Browsers cache static files under their URL: without a version, a visitor
	who loaded an earlier deploy keeps the old CSS/JS after an update (seen in
	production on 2026-12-27: the new Explore page rendered unstyled and its
	answer charts never drew until a hard reload). The hash changes exactly
	when the file does. Cached per process — files never change inside a
	running image.

	:param path: path relative to `web/static/`, e.g. ``"css/site.css"``
	:type path: str
	:return: ``/static/<path>?v=<first 10 hex chars of the SHA-256>``
	:rtype: str
	"""
	digest = hashlib.sha256((BASE_DIR / "static" / path).read_bytes()).hexdigest()[:10]
	return f"/static/{path}?v={digest}"


templates.env.globals["static_url"] = static_url


def render(request: Request, name: str, nav_active: str = "", **context: object) -> HTMLResponse:
	"""Render a template with the common context (CSRF token, active nav entry).

	:param request: current request
	:type request: Request
	:param name: template file name
	:type name: str
	:param nav_active: nav entry to highlight
	:type nav_active: str
	:param context: extra template variables
	:type context: object
	:return: rendered page
	:rtype: HTMLResponse
	"""
	context.update(csrf_token=csrf_token(request), nav_active=nav_active)
	return templates.TemplateResponse(request, name, context)
