"""Étapes et incidents que seul le serveur voit (relevés, questions, clé, limites)."""

import re
import threading
from pathlib import Path

import pytest

from sourcing_intel_cli.proxies_providers import ScrapingBeeKeyError, TargetSiteBlockedError
from sourcing_intel_cli.scrapingbee_usage import CreditBalance
from web.analytics import service
from web.jobs import JobManager
from web.rate_limit import SlidingWindowLimiter
from web.routes import credits, nl, search

FIXTURE = Path(__file__).parent.parent / "fixtures" / "scraped_pages_cards" / "page_1.html"
VID = "b" * 32
HEADERS = {"X-Visit-Id": VID}
KEY = "SECRETKEY987"
KEYWORDS = "wireless earbuds secretword"
QUESTION = "cheapest suppliers in chine secretquestion"


def _page(n: int) -> str:
	html = FIXTURE.read_text(encoding="utf-8")
	return html if n == 1 else html.replace("</span></a></h2>", f" v{n}</span></a></h2>")


class Scraper:
	"""Scraper fake: delivers pages, can be blocked, fail after some pages, or refuse the key."""

	def __init__(self) -> None:
		self.block_at: int | None = None
		self.raise_exc: Exception | None = None

	def __call__(self, *, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		for n in range(1, page_results + 1):
			if self.block_at == n:
				raise TargetSiteBlockedError("captcha", mode=mode)
			on_page(n, _page(n))
		if self.raise_exc is not None:
			raise self.raise_exc


@pytest.fixture
def scraper():
	return Scraper()


@pytest.fixture(autouse=True)
def jobs(monkeypatch, scraper):
	jm = JobManager(scraper=scraper, sessions_root=Path("sessions"), on_finish=search.record_job_outcome)
	monkeypatch.setattr(search, "job_manager", jm)
	monkeypatch.setattr(credits, "credits_limiter", SlidingWindowLimiter(limit=1000, window_seconds=3600))
	monkeypatch.setattr(search, "search_limiter", SlidingWindowLimiter(limit=1000, window_seconds=3600))
	monkeypatch.setattr(nl, "nl_limiter", SlidingWindowLimiter(30, 3600))
	monkeypatch.setattr(nl, "ip_limiter", SlidingWindowLimiter(60, 3600))
	monkeypatch.setattr(nl, "global_limiter", SlidingWindowLimiter(500, 86400))
	monkeypatch.setattr(search, "_failed_modes", type(search._failed_modes)())
	monkeypatch.setattr(
		"web.routes.credits.fetch_credit_balance", lambda key: CreditBalance(max_credits=1000, used_credits=410)
	)
	yield jm
	jm.shutdown()
	assert not [t for t in threading.enumerate() if t.name.startswith("scrape-job")]


@pytest.fixture(autouse=True)
def known_visit(_isolated_analytics):
	"""The visit ``VID`` exists: server steps of an unknown visit are dropped."""
	service.get_analytics()._store.start_visit(VID, "/", "direct", "desktop")


def _rows(sql: str) -> list[tuple]:
	conn = service.get_analytics()._store.connect()
	try:
		return conn.execute(sql).fetchall()
	finally:
		conn.close()


def _steps() -> list[tuple]:
	return _rows("SELECT visit_id, feature, step FROM feature_events ORDER BY rowid")


def _incidents() -> list[tuple]:
	return _rows("SELECT kind, severity, target, message FROM incidents ORDER BY rowid")


def _run_search(client, headers=HEADERS, pages: str = "1", mode: str = "html"):
	client.post("/key", data={"api_key": KEY, "csrf_token": client.csrf})
	response = client.post(
		"/search",
		data={"keywords": KEYWORDS, "mode": mode, "pages": pages, "csrf_token": client.csrf},
		headers={"HX-Request": "true", **headers},
	)
	job_id = re.search(r"/search/jobs/([0-9a-f]+)/progress", response.text).group(1)
	final = search.job_manager.wait(job_id, timeout=10)
	assert final is not None and final.state != "running"
	return final


def _everything_stored() -> str:
	return repr(_steps()) + repr(_incidents())


def test_done_search_stores_first_page_once_and_done(client, scraper):
	_run_search(client, pages="3")
	assert _steps() == [(VID, "search", "first_page"), (VID, "search", "done")]
	assert _incidents() == []


def test_blocked_search_stores_step_and_incident(client, scraper):
	scraper.block_at = 1
	_run_search(client)
	assert _steps() == [(VID, "search", "blocked")]
	[(kind, severity, target, message)] = _incidents()
	assert (kind, severity, target) == ("search_blocked", "warning", "html")
	assert KEYWORDS not in message and KEY not in message


def test_blocked_after_a_page_keeps_first_page(client, scraper):
	scraper.block_at = 2
	_run_search(client, pages="3")
	assert _steps() == [(VID, "search", "first_page"), (VID, "search", "blocked")]


def test_failure_after_page_one_stores_first_page_and_search_failed(client, scraper):
	scraper.raise_exc = RuntimeError(f"boom {KEYWORDS} {KEY}")
	_run_search(client, pages="2")
	assert _steps() == [(VID, "search", "first_page")]
	[(kind, severity, target, message)] = _incidents()
	assert (kind, severity, target) == ("search_failed", "error", "html")
	assert "boom" not in message and KEYWORDS not in message and KEY not in message


@pytest.mark.parametrize("reason", ["quota", "invalid"])
def test_job_key_error_stores_key_refused(client, scraper, reason):
	scraper.raise_exc = ScrapingBeeKeyError(f"x {KEY}", reason=reason)
	_run_search(client)
	[(kind, severity, target, message)] = _incidents()
	assert (kind, severity, target) == ("key_refused", "warning", "search")
	assert KEY not in message and KEYWORDS not in message
	assert _steps() == [(VID, "search", "first_page")], "the fake delivers page 1 before the key error"


def test_search_without_visit_id_stores_no_step_but_the_incident(client, scraper):
	scraper.block_at = 1
	_run_search(client, headers={})
	assert _steps() == []
	assert [i[0] for i in _incidents()] == ["search_blocked"]


def test_key_form_refused_stores_step_and_incident(client, monkeypatch):
	def refuse(key):
		raise ScrapingBeeKeyError(f"x {key}", reason="invalid")

	monkeypatch.setattr("web.routes.credits.fetch_credit_balance", refuse)
	client.post("/key", data={"api_key": KEY, "csrf_token": client.csrf})
	client.get("/credits", headers=HEADERS)
	assert _steps() == [(VID, "key", "refused")]
	[(kind, severity, target, message)] = _incidents()
	assert (kind, severity, target) == ("key_refused", "warning", "credits")
	assert KEY not in message


def test_key_refused_without_visit_id_keeps_only_the_incident(client, monkeypatch):
	def refuse(key):
		raise ScrapingBeeKeyError("x", reason="quota")

	monkeypatch.setattr("web.routes.credits.fetch_credit_balance", refuse)
	client.post("/key", data={"api_key": KEY, "csrf_token": client.csrf})
	client.get("/credits")
	assert _steps() == []
	assert [i[0] for i in _incidents()] == ["key_refused"]


def _spec():
	return {
		"filters": [{"column": "country_name", "op": "==", "value": "chine"}],
		"sort_by": "min_price",
		"ascending": True,
		"limit": 5,
		"columns": ["supplier_name", "min_price"],
	}


def _ask(client, headers=HEADERS, question=QUESTION):
	return client.post(
		"/explore/ask",
		data={"dataset": "example", "question": question, "chart": "auto", "csrf_token": client.csrf},
		headers=headers,
	)


def test_answered_question_stores_a_step(client, monkeypatch):
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: _spec())
	assert _ask(client).status_code == 200
	assert _steps() == [(VID, "nl_question", "answered")]
	assert _incidents() == []


def test_answered_without_visit_id_stores_nothing(client, monkeypatch):
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: _spec())
	_ask(client, headers={})
	assert _steps() == []


def test_question_without_rows_is_not_answered(client, monkeypatch):
	spec = _spec()
	spec["filters"] = [{"column": "country_name", "op": "==", "value": "atlantis"}]
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: spec)
	_ask(client)
	assert _steps() == []


def test_failed_question_stores_incident_without_the_question(client, monkeypatch):
	def boom(question, df):
		raise ValueError(f"secret internal detail {question}")

	monkeypatch.setattr(nl, "build_query_spec", boom)
	_ask(client)
	[(kind, severity, target, message)] = _incidents()
	assert (kind, severity, target) == ("nl_failed", "error", "nl_question")
	assert "ValueError" in message and "secretquestion" not in message and "secret internal" not in message
	assert _steps() == []


def test_failed_question_without_visit_id_still_stores_incident(client, monkeypatch):
	def boom(question, df):
		raise ValueError("x")

	monkeypatch.setattr(nl, "build_query_spec", boom)
	_ask(client, headers={})
	assert [i[0] for i in _incidents()] == ["nl_failed"]


def test_denied_question_limiter_stores_one_rate_limited_row(client, monkeypatch):
	monkeypatch.setattr(nl, "build_query_spec", lambda q, df: _spec())
	monkeypatch.setattr(nl, "nl_limiter", SlidingWindowLimiter(1, 3600))
	assert _ask(client).status_code == 200
	assert _ask(client).status_code == 429
	assert _ask(client).status_code == 429
	assert [i[:3] for i in _incidents()] == [("rate_limited", "info", "/explore/ask")]


def test_denied_search_limiter_stores_rate_limited(client, monkeypatch):
	monkeypatch.setattr(search, "search_limiter", SlidingWindowLimiter(1, 3600))
	_run_search(client)
	client.post(
		"/search",
		data={"keywords": KEYWORDS, "mode": "html", "pages": "1", "csrf_token": client.csrf},
		headers={"HX-Request": "true", **HEADERS},
	)
	assert [i[:3] for i in _incidents() if i[0] == "rate_limited"] == [("rate_limited", "info", "/search")]


def test_denied_credits_limiter_stores_rate_limited(client, monkeypatch):
	monkeypatch.setattr(credits, "credits_limiter", SlidingWindowLimiter(1, 3600))
	client.post("/key", data={"api_key": KEY, "csrf_token": client.csrf})
	client.get("/credits")
	client.get("/credits")
	assert [i[:3] for i in _incidents()] == [("rate_limited", "info", "/credits")]


def test_nothing_sensitive_is_ever_stored(client, scraper):
	scraper.raise_exc = ScrapingBeeKeyError(f"x {KEY}", reason="invalid")
	_run_search(client)
	text = _everything_stored()
	assert KEY not in text and KEYWORDS not in text and "secretword" not in text


def test_refused_key_is_reported_once_until_a_new_key_is_stored(client, monkeypatch):
	def refuse(key):
		raise ScrapingBeeKeyError("x", reason="invalid")

	monkeypatch.setattr("web.routes.credits.fetch_credit_balance", refuse)
	client.post("/key", data={"api_key": KEY, "csrf_token": client.csrf})
	for _ in range(3):
		client.get("/credits", headers=HEADERS)
	assert _steps() == [(VID, "key", "refused")]
	assert [i[0] for i in _incidents()] == ["key_refused"]
	client.post("/key", data={"api_key": "ANOTHERKEY123", "csrf_token": client.csrf})
	client.get("/credits", headers=HEADERS)
	client.get("/credits", headers=HEADERS)
	assert _steps() == [(VID, "key", "refused")] * 2
	assert [i[0] for i in _incidents()] == ["key_refused"] * 2


def test_search_without_products_stores_search_failed(client, scraper):
	search.job_manager._scraper = lambda **kw: kw["on_page"](1, "<html></html>")
	final = _run_search(client)
	assert final.state == "no_products"
	assert _steps() == []
	assert _incidents() == [("search_failed", "error", "html", "No products in the pages read")]
