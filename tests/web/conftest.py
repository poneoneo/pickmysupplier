import re

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from web.main import create_app
from web.sessions import require_csrf


def _make_client(app) -> TestClient:
	"""Build a client and read its session's CSRF token from a first page.

	:param app: application under test
	:type app: fastapi.FastAPI
	:return: client with a ``csrf`` attribute
	:rtype: TestClient
	"""
	client = TestClient(app)
	html = client.get("/help").text
	client.csrf = re.search(r'<meta name="csrf-token" content="([0-9a-f]+)"', html).group(1)
	return client


@pytest.fixture
def app(tmp_path, monkeypatch):
	"""App with a test-only POST route guarded by ``require_csrf``."""
	monkeypatch.chdir(tmp_path)
	application = create_app(secret_key="test")

	@application.post("/_csrf-probe", dependencies=[Depends(require_csrf)])
	def _csrf_probe() -> dict:
		return {"ok": True}

	return application


@pytest.fixture
def client(app):
	return _make_client(app)


@pytest.fixture
def client_a(app):
	return _make_client(app)


@pytest.fixture
def client_b(app):
	return _make_client(app)


@pytest.fixture(autouse=True)
def _isolated_analytics(tmp_path, monkeypatch):
	"""Every test writes analytics to its own temporary database, with notifications off."""
	from web.analytics import service
	from web.analytics.notify import Notifier
	from web.analytics.store import AnalyticsStore

	monkeypatch.delenv("NTFY_TOPIC", raising=False)
	store = AnalyticsStore(tmp_path / "isolated-analytics" / "analytics.sqlite")
	service.set_analytics(service.Analytics(store, Notifier(topic=None)))
	yield
	service.set_analytics(None)
	store.close()


@pytest.fixture(autouse=True)
def _offline_demo(monkeypatch):
	"""Never call Groq while building the example dataset; reset the Home chart cache."""
	from web.routes import pages

	monkeypatch.setattr(
		"sourcing_intel_cli.ingest.summarize_product_names", lambda names: {n: n for n in names}
	)
	pages.demo_charts.cache_clear()
	yield
	pages.demo_charts.cache_clear()


@pytest.fixture
def client_with_evil_demo(app, monkeypatch):
	"""Client whose example dataset has a supplier name that tries to close the script tag."""
	from web.routes import pages

	real = pages._load_demo_df

	def evil():
		df = real().copy()
		df["supplier_name"] = "</script><img src=x onerror=alert(1)>"
		return df

	monkeypatch.setattr(pages, "_load_demo_df", evil)
	pages.demo_charts.cache_clear()
	return _make_client(app)
