"""FastAPI application factory for the PickMySupplier site."""

import asyncio
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from loguru import logger
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import ClientDisconnect

from sourcing_intel_cli.datasets import cleanup_stale_sessions
from web.admin.auth import router as admin_router
from web.admin.routes import router as admin_views_router
from web.analytics.routes import router as analytics_router
from web.analytics.service import get_analytics
from web.rendering import BASE_DIR
from web.routes import search as search_routes
from web.routes.credits import router as credits_router
from web.routes.explore import router as explore_router
from web.routes.nl import router as nl_router
from web.routes.pages import router as pages_router
from web.routes.pages import warm_demo_charts
from web.routes.search import router as search_router


async def _warm_in_background() -> None:
	"""Warm the Home charts off the event loop; a failure is logged, never raised."""
	try:
		await asyncio.to_thread(warm_demo_charts)
	except Exception:  # noqa: BLE001
		logger.exception("Warming the Home charts failed; Home will retry on first request")


PURGE_INTERVAL_SECONDS = 3600


async def _purge_loop(interval: float = PURGE_INTERVAL_SECONDS) -> None:
	"""Delete visitors' data older than 48 h, now and then every ``interval`` seconds.

	Sessions with a running search are kept. The same pass deletes analytics
	older than 90 days and sends the hourly visit digest. A failure is logged
	and never stops the loop.

	:param interval: seconds between two passes
	:type interval: float
	:return: never returns normally (cancelled on shutdown)
	:rtype: None
	"""
	while True:
		try:
			keep = search_routes.job_manager.running_session_ids()
			await asyncio.to_thread(cleanup_stale_sessions, keep=keep)
		except Exception:  # noqa: BLE001
			logger.exception("Purge of stale sessions failed; will retry at the next pass")
		try:
			await asyncio.to_thread(get_analytics().hourly)
		except Exception:  # noqa: BLE001
			logger.exception("Hourly analytics pass failed; will retry at the next pass")
		await asyncio.sleep(interval)


def _client_disconnected(request: Request, exc: ClientDisconnect) -> Response:
	"""Answer a client that left mid-request: not a server fault, so no incident and no alert.

	Nobody reads this response; a 400 keeps the access log from showing a 500.

	:param request: request whose client disconnected
	:type request: Request
	:param exc: the disconnection
	:type exc: ClientDisconnect
	:return: empty 400 response
	:rtype: Response
	"""
	return Response(status_code=400)


def _incident_target(request: Request) -> str:
	"""Route template of the request (``/explore/{slug}``), else its raw path.

	The template keeps client-chosen path parameters out of the database and the
	notifications, and gives each route a single fingerprint.

	:param request: request that failed
	:type request: Request
	:return: target of the ``server_error`` incident
	:rtype: str
	"""
	template = getattr(request.scope.get("route"), "path", None)
	return template if isinstance(template, str) and template else request.url.path


def _record_server_error(request: Request, exc: Exception) -> Response:
	"""Record an unhandled exception as a ``server_error`` incident and answer a plain 500.

	Only the exception type is recorded, never its message (it may carry typed
	text or a key). A client disconnection reaching this handler is not recorded.

	:param request: request that failed
	:type request: Request
	:param exc: unhandled exception
	:type exc: Exception
	:return: generic 500 response (empty 400 for a disconnection)
	:rtype: Response
	"""
	if isinstance(exc, ClientDisconnect):
		return _client_disconnected(request, exc)
	get_analytics().incident("server_error", "error", _incident_target(request), f"Unhandled {type(exc).__name__}")
	return PlainTextResponse("Internal Server Error", status_code=500)


@asynccontextmanager
async def lifespan(app: FastAPI):
	"""Record the start, then run the Home chart warm-up and the hourly purge in the background.

	On shutdown, running searches are not waited for: a restart interrupts
	them (their pages already stored stay in the visitor's database). The
	analytics store is closed last, without ever raising.
	"""
	await asyncio.to_thread(get_analytics().incident, "app_started", "info", "app", "Application started")
	app.state.warm_task = asyncio.create_task(_warm_in_background())
	app.state.purge_task = asyncio.create_task(_purge_loop())
	yield
	app.state.warm_task.cancel()
	app.state.purge_task.cancel()
	search_routes.job_manager.shutdown(wait=False)
	try:
		get_analytics().close()
	except Exception as error:  # noqa: BLE001
		logger.warning("Analytics close failed: {}", type(error).__name__)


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
	app = FastAPI(title="PickMySupplier", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
	app.state.secret_key = key
	app.add_middleware(
		SessionMiddleware,
		secret_key=key,
		session_cookie="pms_session",
		same_site="lax",
		https_only=os.environ.get("WEB_HTTPS_ONLY") == "1",
	)
	app.add_exception_handler(ClientDisconnect, _client_disconnected)
	app.add_exception_handler(Exception, _record_server_error)
	app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

	@app.get("/health")
	def health() -> dict:
		return {"status": "ok"}

	app.include_router(pages_router)
	app.include_router(credits_router)
	app.include_router(explore_router)
	app.include_router(nl_router)
	app.include_router(search_router)
	app.include_router(analytics_router)
	app.include_router(admin_router)
	app.include_router(admin_views_router)

	return app


app = create_app()
