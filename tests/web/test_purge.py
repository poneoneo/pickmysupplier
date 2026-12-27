"""La purge périodique des sessions de plus de 48 h, lancée par le lifespan."""

import asyncio
import time

from fastapi.testclient import TestClient

from web import main as web_main


def test_lifespan_schedules_the_purge(monkeypatch):
	calls: list[object] = []
	monkeypatch.setattr(web_main, "cleanup_stale_sessions", lambda **kw: calls.append(kw))
	monkeypatch.setattr(web_main, "warm_demo_charts", lambda: None, raising=False)
	app = web_main.create_app(secret_key="k")
	with TestClient(app):
		assert not app.state.purge_task.done()
		deadline = time.time() + 5
		while not calls and time.time() < deadline:
			time.sleep(0.05)
	assert calls, "the purge never ran at startup"
	assert app.state.purge_task.cancelled() or app.state.purge_task.done()


def test_purge_skips_sessions_with_a_running_job(monkeypatch):
	seen: list[object] = []
	monkeypatch.setattr(web_main.search_routes.job_manager, "running_session_ids", lambda: {"abc123def456"})
	monkeypatch.setattr(web_main, "cleanup_stale_sessions", lambda **kw: seen.append(kw["keep"]))

	async def once() -> None:
		task = asyncio.create_task(web_main._purge_loop(interval=3600))
		await asyncio.sleep(0.2)
		task.cancel()

	asyncio.run(once())
	assert seen and seen[0] == {"abc123def456"}


def test_purge_failure_is_logged_and_loop_continues(monkeypatch):
	attempts: list[int] = []

	def flaky(**kw) -> None:
		attempts.append(1)
		if len(attempts) == 1:
			raise OSError("disk hiccup")

	monkeypatch.setattr(web_main, "cleanup_stale_sessions", flaky)
	errors: list[str] = []
	monkeypatch.setattr(web_main.logger, "exception", lambda msg, *a, **k: errors.append(msg))

	async def run() -> None:
		task = asyncio.create_task(web_main._purge_loop(interval=0.05))
		await asyncio.sleep(0.5)
		task.cancel()

	asyncio.run(run())
	assert len(attempts) >= 2
	assert errors
