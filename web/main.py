"""FastAPI application factory for the PickMySupplier site."""

import os
import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from loguru import logger
from starlette.middleware.sessions import SessionMiddleware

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


def create_app(*, secret_key: str | None = None) -> FastAPI:
	"""Build the application.

	:param secret_key: signing key; defaults to ``WEB_SECRET_KEY``, else a random
		per-process key (sessions then do not survive a restart)
	:type secret_key: str | None
	:return: configured application
	:rtype: FastAPI
	"""
	key = secret_key or os.environ.get("WEB_SECRET_KEY")
	if not key:
		key = secrets.token_hex(32)
		logger.warning("WEB_SECRET_KEY not set: using a random key, sessions reset on restart")
	app = FastAPI(title="PickMySupplier", docs_url=None, redoc_url=None, openapi_url=None)
	app.state.secret_key = key
	app.add_middleware(
		SessionMiddleware,
		secret_key=key,
		session_cookie="pms_session",
		same_site="lax",
		https_only=os.environ.get("WEB_HTTPS_ONLY") == "1",
	)
	app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

	@app.get("/health")
	def health() -> dict:
		return {"status": "ok"}

	@app.get("/help", response_class=HTMLResponse)
	def help_page(request: Request) -> HTMLResponse:
		return render(request, "help.html", nav_active="help")

	return app


app = create_app()
