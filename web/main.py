"""FastAPI application factory for the PickMySupplier site."""

import asyncio
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from loguru import logger
from starlette.middleware.sessions import SessionMiddleware

from web.rendering import BASE_DIR
from web.routes.pages import router as pages_router
from web.routes.pages import warm_demo_charts


@asynccontextmanager
async def lifespan(_app: FastAPI):
	"""Warm the Home charts at startup; a failure never prevents the app from starting."""
	try:
		await asyncio.to_thread(warm_demo_charts)
	except Exception:  # noqa: BLE001
		logger.exception("Warming the Home charts failed; Home will retry on first request")
	yield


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

	return app


app = create_app()
