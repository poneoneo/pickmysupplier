"""Template rendering shared by the app factory and every router."""

from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from web.sessions import csrf_token

BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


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
