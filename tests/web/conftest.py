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
