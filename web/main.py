"""FastAPI application factory for the PickMySupplier site."""

import asyncio
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from loguru import logger
from starlette.middleware.sessions import SessionMiddleware

from sourcing_intel_cli.datasets import cleanup_stale_sessions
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

	Sessions with a running search are kept. A failure is logged and never
	stops the loop.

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
		await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
	"""Start the Home chart warm-up and the hourly session purge in the background.

	On shutdown, running searches are not waited for: a restart interrupts
	them (their pages already stored stay in the visitor's database).
	"""
	app.state.warm_task = asyncio.create_task(_warm_in_background())
	app.state.purge_task = asyncio.create_task(_purge_loop())
	yield
	app.state.warm_task.cancel()
	app.state.purge_task.cancel()
	search_routes.job_manager.shutdown(wait=False)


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
	app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

	@app.get("/health")
	def health() -> dict:
		return {"status": "ok"}

	app.include_router(pages_router)
	app.include_router(credits_router)
	app.include_router(explore_router)
	app.include_router(nl_router)
	app.include_router(search_router)

	return app


app = create_app()
