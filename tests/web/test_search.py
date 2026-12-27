import re
import threading
from pathlib import Path

import pytest

from sourcing_intel_cli.proxies_providers import ScrapingBeeKeyError, TargetSiteBlockedError
from sourcing_intel_cli.scrapingbee_usage import CreditBalance
from web.jobs import JobManager
from web.rate_limit import SlidingWindowLimiter

FIXTURE = Path(__file__).parent.parent / "fixtures" / "scraped_pages_cards" / "page_1.html"
HTMX = {"HX-Request": "true"}


def _page(n: int) -> str:
	"""Fixture page (3 offers) whose product titles are made distinct for page `n` (> 1)."""
	html = FIXTURE.read_text(encoding="utf-8")
	return html if n == 1 else html.replace("</span></a></h2>", f" v{n}</span></a></h2>")


class FakeScraper:
	"""Scraper stand-in: hands the requested pages to `on_page`; can block, fail, or pause after page 1."""

	def __init__(self) -> None:
		self.block_at: int | None = None
		self.raise_exc: Exception | None = None
		self.gate: threading.Event | None = None
		self.page1_done = threading.Event()
		self.calls: list[dict] = []

	def __call__(self, *, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		self.calls.append({"key_words": key_words, "page_results": page_results, "mode": mode, "api_key": api_key})
		for n in range(1, page_results + 1):
			if self.block_at == n:
				raise TargetSiteBlockedError("captcha", mode=mode)
			if n > 1 and self.gate is not None:
				self.gate.wait(10)
			on_page(n, _page(n))
			if n == 1:
				self.page1_done.set()
		if self.raise_exc is not None:
			raise self.raise_exc


@pytest.fixture
def fake():
	return FakeScraper()


@pytest.fixture(autouse=True)
def search_jobs(monkeypatch, fake):
	"""Replace the route's JobManager with a fake-scraper one; join its threads at teardown.

	Requests ``monkeypatch`` so its teardown (which undoes the app fixture's
	chdir) runs after the threads are joined.
	"""
	from web.routes import credits, search

	managers: list[JobManager] = []

	def make(**kwargs) -> JobManager:
		jm = JobManager(scraper=fake, sessions_root=Path("sessions"), on_finish=search.record_job_outcome, **kwargs)
		managers.append(jm)
		monkeypatch.setattr(search, "job_manager", jm)
		return jm

	make()
	monkeypatch.setattr(credits, "credits_limiter", SlidingWindowLimiter(limit=1000, window_seconds=3600))
	monkeypatch.setattr(search, "search_limiter", SlidingWindowLimiter(limit=1000, window_seconds=3600), raising=False)
	monkeypatch.setattr(search, "_failed_modes", type(search._failed_modes)())
	yield make
	if fake.gate is not None:
		fake.gate.set()
	for jm in managers:
		jm.shutdown()
	assert not [t for t in threading.enumerate() if t.name.startswith("scrape-job")]


@pytest.fixture
def fake_balance_590(monkeypatch):
	monkeypatch.setattr(
		"web.routes.credits.fetch_credit_balance",
		lambda key: CreditBalance(max_credits=1000, used_credits=410),
	)


def _add_key(client, key: str = "SECRETKEY987") -> None:
	client.post("/key", data={"api_key": key, "csrf_token": client.csrf})


@pytest.fixture
def client_with_key_590(client, fake_balance_590):
	_add_key(client)
	return client


@pytest.fixture
def blocking_scraper(fake):
	fake.block_at = 1
	return fake


def _job_id(html: str) -> str:
	return re.search(r"/search/jobs/([0-9a-f]+)/progress", html).group(1)


def _start(client, keywords: str = "wireless earbuds", mode: str = "html", pages: str = "1", headers: dict | None = None):
	return client.post(
		"/search",
		data={"keywords": keywords, "mode": mode, "pages": pages, "csrf_token": client.csrf},
		headers=HTMX if headers is None else headers,
	)


def _progress(client, job_id: str, shown: int = 0, seen: int = 0):
	return client.get(f"/search/jobs/{job_id}/progress?shown={shown}&seen={seen}", headers=HTMX)


def _poll_until_286(client, job_id: str):
	"""Wait for the background job to end, then poll once: the answer must stop the polling."""
	from web.routes import search

	final = search.job_manager.wait(job_id, timeout=10)
	assert final is not None and final.state != "running", "job did not finish within 10 s"
	response = _progress(client, job_id)
	assert response.status_code == 286
	return response


def _start_and_finish(client, mode: str = "html", keywords: str = "wireless earbuds", pages: str = "1"):
	response = _start(client, keywords=keywords, mode=mode, pages=pages)
	return _poll_until_286(client, _job_id(response.text))


def _rows(html: str) -> int:
	return html.count('class="offer-row"')


# --- Form and estimate ---------------------------------------------------------


def test_search_page_without_key(client):
	response = client.get("/search")
	html = response.text
	assert response.status_code == 200
	assert 'name="keywords"' in html and 'name="pages"' in html and 'name="mode"' in html
	assert "Search API" in html and "Results page" in html
	assert "certification names" in html  # what a mode gains / lacks
	assert re.search(r'<button[^>]*type="submit"[^>]*disabled', html)
	assert 'hx-get="/key?slot=search-key-slot"' in html
	assert 'value="1"' in html  # one page by default


def test_search_page_with_key_enables_button(client_with_key_590):
	html = client_with_key_590.get("/search").text
	assert not re.search(r'<button[^>]*type="submit"[^>]*disabled', html)
	assert "SECRETKEY987" not in html


def test_estimate_with_balance(client_with_key_590):
	html = client_with_key_590.get("/search/estimate?mode=html&pages=2").text
	# 2 pages x 75 credits; 410 used of 1,000 before the search.
	assert "≈ 120 products · ≈ 2 min · 150 credits · 560 / 1,000 used after this search" in html
	assert "left" not in html and "This may use more credits" not in html


def test_estimate_without_key_omits_used_after(client):
	html = client.get("/search/estimate?mode=api&pages=3").text
	assert "30 credits" in html and "used after" not in html and "left" not in html


def test_estimate_warns_when_cost_exceeds_balance(client_with_key_590):
	html = client_with_key_590.get("/search/estimate?mode=html&pages=10").text
	assert "750 credits · 1,160 / 1,000 used after this search" in html
	assert "This may use more credits than you have left — the search stops by itself when they run out." in html


def test_estimate_bad_pages_is_inline_error(client):
	for pages in ("0", "51", "abc", "", "9" * 5000):
		response = client.get(f"/search/estimate?mode=html&pages={pages}")
		assert response.status_code == 200 and "from 1 to 50" in response.text


def test_estimate_uses_the_credit_limiter(client_with_key_590, monkeypatch):
	from web.routes import credits

	monkeypatch.setattr(credits, "credits_limiter", SlidingWindowLimiter(limit=1, window_seconds=3600))
	assert "560 / 1,000 used after" in client_with_key_590.get("/search/estimate?mode=html&pages=2").text
	html = client_with_key_590.get("/search/estimate?mode=html&pages=2").text
	assert "150 credits" in html and "used after" not in html


def test_estimate_with_refused_key_omits_used_after(client, monkeypatch):
	def refused(key):
		raise ScrapingBeeKeyError("x", reason="invalid")

	monkeypatch.setattr("web.routes.credits.fetch_credit_balance", refused)
	_add_key(client)
	response = client.get("/search/estimate?mode=html&pages=1")
	assert response.status_code == 200 and "75 credits" in response.text and "used after" not in response.text


# --- Starting a search ------------------------------------------------------------


def test_start_requires_key_and_csrf(client):
	assert client.post("/search", data={"keywords": "x", "mode": "html", "pages": "1"}).status_code == 403


def test_start_without_key_asks_for_it(client, fake):
	response = _start(client)
	assert response.status_code == 200 and "Add your ScrapingBee key" in response.text
	assert fake.calls == []


@pytest.mark.parametrize(
	("keywords", "mode", "pages", "message"),
	[
		("   ", "html", "1", "Enter the keywords"),
		("x" * 201, "html", "1", "200 characters"),
		("earbuds", "html", "0", "from 1 to 50"),
		("earbuds", "html", "51", "from 1 to 50"),
		("earbuds", "html", "two", "from 1 to 50"),
		("earbuds", "html", "9" * 5000, "from 1 to 50"),
		("earbuds", "bogus", "1", "Choose a scraping mode"),
	],
)
def test_bad_input_gives_inline_errors(client_with_key_590, fake, keywords, mode, pages, message):
	response = _start(client_with_key_590, keywords=keywords, mode=mode, pages=pages)
	assert response.status_code == 200 and message in response.text
	assert 'class="field-error"' in response.text
	assert fake.calls == [] and "/search/jobs/" not in response.text


def test_bad_input_without_htmx_rerenders_the_page(client_with_key_590):
	response = _start(client_with_key_590, keywords="  ", headers={})
	assert response.status_code == 200 and "<html" in response.text and "Enter the keywords" in response.text


def test_keywords_are_stripped_and_key_passed_to_scraper(client_with_key_590, fake):
	_start_and_finish(client_with_key_590, keywords="  wireless earbuds  ", mode="api", pages="2")
	(call,) = fake.calls
	assert call == {"key_words": "wireless earbuds", "page_results": 2, "mode": "api", "api_key": "SECRETKEY987"}


def test_start_then_poll_until_done(client_with_key_590):
	r = _start(client_with_key_590)
	assert r.status_code == 200 and 'id="offer-rows"' in r.text
	job_id = _job_id(r.text)
	final = _poll_until_286(client_with_key_590, job_id)
	assert "Compare them" in final.text and "3 offers from" in final.text
	link = re.search(r'href="(/explore\?dataset=[^"]+)"', final.text).group(1)
	assert link == "/explore?dataset=wireless+earbuds"
	explore = client_with_key_590.get(link.replace("&amp;", "&"))
	assert explore.status_code == 200 and "selected>wireless earbuds<" in explore.text and "This dataset has no offers yet" not in explore.text


def test_running_search_shows_progress_and_polls(client_with_key_590, fake):
	fake.gate = threading.Event()
	job_id = _job_id(_start(client_with_key_590, pages="2").text)
	assert fake.page1_done.wait(10)
	response = _progress(client_with_key_590, job_id)
	assert response.status_code == 200
	assert 'hx-trigger="every 2s"' in response.text and "<progress" in response.text
	assert "Page 2 of 2" in response.text and "left" in response.text
	assert f"/search/jobs/{job_id}/progress?shown=3&amp;seen=1" in response.text
	# Reloading the page while it runs picks the polling up again.
	assert f"/search/jobs/{job_id}/progress" in client_with_key_590.get("/search").text


def test_rows_are_appended_not_replaced(client_with_key_590, fake):
	fake.gate = threading.Event()
	job_id = _job_id(_start(client_with_key_590, pages="2").text)
	assert fake.page1_done.wait(10)

	first = _progress(client_with_key_590, job_id, shown=0, seen=0)
	assert first.status_code == 200 and _rows(first.text) == 3
	assert 'hx-swap-oob="beforeend:#offer-rows"' in first.text and "+3 new offers" in first.text
	assert first.headers.get("HX-Trigger") == "credits-changed"

	idle = _progress(client_with_key_590, job_id, shown=3, seen=1)
	assert idle.status_code == 200 and _rows(idle.text) == 0 and "new offer" not in idle.text
	assert "HX-Trigger" not in idle.headers

	fake.gate.set()
	from web.routes import search

	search.job_manager.wait(job_id, timeout=10)
	last = _progress(client_with_key_590, job_id, shown=3, seen=1)
	assert last.status_code == 286 and _rows(last.text) == 3
	assert last.text.count(" v2") == 3  # only page 2's offers, appended at the bottom
	# The final answer refreshes credits after its swap (see test_final_answer_refreshes_credits_after_swap).
	assert last.headers.get("HX-Trigger-After-Swap") == "credits-changed"
	assert "6 offers from" in last.text


def test_unknown_job_stops_polling(client):
	r = client.get("/search/jobs/deadbeef/progress?shown=0")
	assert r.status_code == 286 and "was interrupted" in r.text and 'href="/explore"' in r.text


def test_other_sessions_job_is_not_shown(client_a, client_b, fake_balance_590):
	_add_key(client_a)
	job_id = _job_id(_start(client_a).text)
	from web.routes import search

	search.job_manager.wait(job_id, timeout=10)
	r = _progress(client_b, job_id)
	assert r.status_code == 286 and "was interrupted" in r.text and "Acme" not in r.text


def _assert_message_only(response, text: str) -> None:
	"""The answer goes to the message slot and leaves #job-area (live table, polling, Retry form) alone."""
	assert response.status_code == 200 and text in response.text
	assert response.headers.get("HX-Retarget") == "#search-message"
	assert response.headers.get("HX-Reswap") == "innerHTML"
	assert 'id="job"' not in response.text and "offer-rows" not in response.text


def test_already_running(client_with_key_590, fake):
	fake.gate = threading.Event()
	_start(client_with_key_590, pages="2")
	assert fake.page1_done.wait(10)
	response = _start(client_with_key_590, keywords="headsets")
	_assert_message_only(response, "A search is already running for you.")


def test_server_busy(client_a, client_b, fake, fake_balance_590, search_jobs):
	search_jobs(max_workers=1)
	fake.gate = threading.Event()
	_add_key(client_a)
	_add_key(client_b, "OTHERKEY123")
	_start(client_a, pages="2")
	assert fake.page1_done.wait(10)
	response = _start(client_b)
	_assert_message_only(response, "Server busy, try again in a minute.")


def test_retry_answered_server_busy_keeps_the_failed_block(client_a, client_b, fake, fake_balance_590, search_jobs):
	search_jobs(max_workers=1)
	_add_key(client_a)
	_add_key(client_b, "OTHERKEY123")
	fake.block_at = 1
	final = _start_and_finish(client_a, mode="api", pages="2")
	job_id = re.search(r'name="job_id" value="([0-9a-f]+)"', final.text).group(1)
	fake.block_at = None
	fake.gate = threading.Event()
	_start(client_b, pages="2")
	assert fake.page1_done.wait(10)
	retry = client_a.post("/search/retry", data={"job_id": job_id, "csrf_token": client_a.csrf}, headers=HTMX)
	_assert_message_only(retry, "Server busy, try again in a minute.")


def test_bad_input_leaves_the_running_search_alone(client_with_key_590, fake):
	fake.gate = threading.Event()
	_start(client_with_key_590, pages="2")
	assert fake.page1_done.wait(10)
	response = _start(client_with_key_590, keywords="   ")
	_assert_message_only(response, "Enter the keywords")
	assert 'class="field-error"' in response.text


def test_started_search_clears_the_message_slot(client_with_key_590):
	response = _start(client_with_key_590)
	assert 'id="job"' in response.text
	assert '<div id="search-message" hx-swap-oob="innerHTML"></div>' in response.text


def test_search_page_has_a_message_slot_outside_the_job_area(client):
	html = client.get("/search").text
	assert html.index('id="search-message"') < html.index('id="job-area"')


def test_busy_without_htmx_renders_the_message_on_the_page(client_with_key_590, fake):
	fake.gate = threading.Event()
	_start(client_with_key_590, pages="2")
	assert fake.page1_done.wait(10)
	page = _start(client_with_key_590, keywords="headsets", headers={})
	assert "<html" in page.text and "A search is already running for you." in page.text
	# The running search is still on the page, polling.
	assert "/search/jobs/" in page.text and 'hx-trigger="every 2s"' in page.text


# --- Per-connection limit on searches ------------------------------------------------


TOO_MANY = "Too many searches from your connection — try again later."


@pytest.fixture
def two_searches_per_hour(monkeypatch):
	from web.routes import search

	monkeypatch.setattr(search, "search_limiter", SlidingWindowLimiter(limit=2, window_seconds=3600))


def test_searches_are_limited_per_connection(client_with_key_590, fake, two_searches_per_hour):
	_start_and_finish(client_with_key_590)
	_start_and_finish(client_with_key_590, keywords="headsets")
	response = _start(client_with_key_590, keywords="cables")
	_assert_message_only(response, TOO_MANY)
	assert len(fake.calls) == 2


def test_retries_count_toward_the_search_limit(client_with_key_590, fake, two_searches_per_hour):
	fake.block_at = 1
	_start_and_finish(client_with_key_590, mode="api")
	final = _start_and_finish(client_with_key_590, mode="api", keywords="headsets")
	job_id = re.search(r'name="job_id" value="([0-9a-f]+)"', final.text).group(1)
	retry = client_with_key_590.post(
		"/search/retry", data={"job_id": job_id, "csrf_token": client_with_key_590.csrf}, headers=HTMX
	)
	_assert_message_only(retry, TOO_MANY)
	assert len(fake.calls) == 2


def test_refused_starts_do_not_use_up_the_limit(client_with_key_590, fake, two_searches_per_hour):
	fake.gate = threading.Event()
	first = _start(client_with_key_590, pages="2")
	assert fake.page1_done.wait(10)
	for _ in range(3):
		_assert_message_only(_start(client_with_key_590, keywords="x"), "A search is already running for you.")
	fake.gate.set()
	_poll_until_286(client_with_key_590, _job_id(first.text))
	assert 'id="job"' in _start(client_with_key_590, keywords="headsets").text


# --- End states ---------------------------------------------------------------------


def test_blocked_offers_retry_with_other_mode(client_with_key_590, blocking_scraper):
	final = _start_and_finish(client_with_key_590, mode="api")
	assert "Retry with Results page mode" in final.text
	assert "Search API" in final.text and "captcha" in final.text and "10 credits spent" in final.text
	assert 'hx-post="/search/retry"' in final.text and client_with_key_590.csrf in final.text


def test_retry_starts_the_other_mode(client_with_key_590, fake):
	fake.block_at = 1
	final = _start_and_finish(client_with_key_590, mode="api", pages="2")
	job_id = re.search(r'name="job_id" value="([0-9a-f]+)"', final.text).group(1)
	fake.block_at = None
	retry = client_with_key_590.post(
		"/search/retry", data={"job_id": job_id, "csrf_token": client_with_key_590.csrf}, headers=HTMX
	)
	assert retry.status_code == 200
	done = _poll_until_286(client_with_key_590, _job_id(retry.text))
	assert "Compare them" in done.text
	assert [c["mode"] for c in fake.calls] == ["api", "html"]
	assert fake.calls[1]["key_words"] == "wireless earbuds" and fake.calls[1]["page_results"] == 2


def test_retry_requires_csrf(client_with_key_590):
	assert client_with_key_590.post("/search/retry", data={"job_id": "deadbeef"}).status_code == 403


def test_retry_unknown_job(client_with_key_590, fake):
	r = client_with_key_590.post(
		"/search/retry", data={"job_id": "deadbeef", "csrf_token": client_with_key_590.csrf}, headers=HTMX
	)
	assert r.status_code == 200 and "was interrupted" in r.text and fake.calls == []


def test_both_modes_failed_points_to_example(client_with_key_590, blocking_scraper):
	_start_and_finish(client_with_key_590, mode="api")
	final = _start_and_finish(client_with_key_590, mode="html")
	assert "already failed in this session too" in final.text and "Retry with" not in final.text
	assert "/explore?dataset=example" in final.text


def test_failed_modes_marked_on_the_form(client_with_key_590, blocking_scraper):
	_start_and_finish(client_with_key_590, mode="api")
	html = client_with_key_590.get("/search").text
	assert html.count("failed earlier in this session") == 1


def test_blocked_on_page_2_keeps_page_1(client_with_key_590, fake):
	fake.block_at = 2
	final = _start_and_finish(client_with_key_590, mode="html", pages="2")
	assert _rows(final.text) == 3 and "Retry with Search API mode" in final.text
	assert "/explore?dataset=wireless+earbuds" in final.text


def test_no_products_offers_other_mode(client_with_key_590, monkeypatch, fake):
	monkeypatch.setitem(globals(), "_page", lambda n: "<html><body><p>No results</p></body></html>")
	final = _start_and_finish(client_with_key_590, mode="html")
	assert "no product could be read" in final.text and "Retry with Search API mode" in final.text


@pytest.mark.parametrize(
	("reason", "text"),
	[("quota", "has no credits left"), ("invalid", "was refused (invalid, expired, or revoked)")],
)
def test_key_error_messages(client_with_key_590, fake, reason, text):
	fake.block_at = None
	fake.raise_exc = ScrapingBeeKeyError("x", reason=reason)
	final = _start_and_finish(client_with_key_590)
	assert text in final.text and "Retry with" not in final.text


def test_failed_shows_generic_message(client_with_key_590, fake):
	fake.raise_exc = RuntimeError("boom at https://app.scrapingbee.com/?api_key=SECRETKEY987")
	final = _start_and_finish(client_with_key_590)
	assert "The search failed. Try again in a moment." in final.text
	assert "boom" not in final.text and "SECRETKEY987" not in final.text


# --- Navigation and lifecycle ---------------------------------------------------------


def test_nav_and_home_link_to_search(client):
	assert 'href="/search"' in client.get("/help").text
	assert 'href="/search"' in client.get("/").text
	assert "/classic/scraper" not in client.get("/").text


def test_lifespan_shuts_the_job_manager_down_without_waiting(app, monkeypatch):
	from fastapi.testclient import TestClient

	from web.routes import search

	calls = []
	real = search.job_manager.shutdown

	def shutdown(wait: bool = True) -> None:
		calls.append(wait)
		real(wait=wait)

	monkeypatch.setattr(search.job_manager, "shutdown", shutdown)
	with TestClient(app):
		pass
	assert calls == [False]


# --- Review fixes ---------------------------------------------------------------------


def _retry(client, job_id: str):
	return client.post("/search/retry", data={"job_id": job_id, "csrf_token": client.csrf}, headers=HTMX)


def _final(job_id: str):
	from web.routes import search

	final = search.job_manager.wait(job_id, timeout=10)
	assert final is not None and final.state != "running"
	return final


def test_retry_keeps_the_first_attempts_offers(client_with_key_590, fake):
	from sourcing_intel_cli.explore_data import load_products_with_suppliers

	fake.block_at = 2
	first_id = _job_id(_start(client_with_key_590, mode="html", pages="2").text)
	first = _final(first_id)
	assert first.state == "blocked" and len(load_products_with_suppliers(first.db_path)) == 3

	fake.block_at = None
	retry = _retry(client_with_key_590, first_id)
	assert "3 offers from the Results page attempt are kept" in retry.text
	assert 'href="/explore?dataset=wireless+earbuds"' in retry.text
	second = _final(_job_id(retry.text))
	assert second.db_path != first.db_path and second.db_path.name.endswith(".search_api.sqlite")

	# The paid-for offers of the blocked attempt are still there, the retry has its own.
	assert len(load_products_with_suppliers(first.db_path)) == 3
	assert len(load_products_with_suppliers(second.db_path)) == 6

	done = _progress(client_with_key_590, second.id)
	assert done.status_code == 286 and "Compare them" in done.text
	assert 'href="/explore?dataset=wireless+earbuds+%28search+api%29"' in done.text
	explore = client_with_key_590.get("/explore?dataset=wireless+earbuds+%28search+api%29")
	assert explore.status_code == 200
	assert "<option value=\"wireless earbuds\"" in explore.text
	assert "selected>wireless earbuds (search api)<" in explore.text


def test_outcome_recorded_without_polling(client_with_key_590, blocking_scraper):
	_final(_job_id(_start(client_with_key_590, mode="api").text))
	assert client_with_key_590.get("/search").text.count("failed earlier in this session") == 1
	second = _job_id(_start(client_with_key_590, mode="html").text)
	_final(second)
	calls = len(blocking_scraper.calls)
	response = _retry(client_with_key_590, second)
	assert response.status_code == 200 and "already failed in this session too" in response.text
	assert "/search/jobs/" not in response.text and len(blocking_scraper.calls) == calls


def test_retry_refused_for_a_finished_search(client_with_key_590, fake):
	job_id = _job_id(_start(client_with_key_590).text)
	_final(job_id)
	response = _retry(client_with_key_590, job_id)
	assert response.status_code == 200 and "Only a search the marketplace blocked can be retried" in response.text
	assert "/search/jobs/" not in response.text and len(fake.calls) == 1


def test_retry_refused_for_another_sessions_job(client_a, client_b, fake, fake_balance_590):
	fake.block_at = 1
	_add_key(client_a)
	_add_key(client_b, "OTHERKEY123")
	job_id = _job_id(_start(client_a, mode="api").text)
	_final(job_id)
	response = _retry(client_b, job_id)
	assert response.status_code == 200 and "was interrupted" in response.text and len(fake.calls) == 1


def test_final_answer_refreshes_credits_after_swap(client_with_key_590, fake):
	for setup in (lambda: None, lambda: setattr(fake, "block_at", 1)):
		setup()
		job_id = _job_id(_start(client_with_key_590, mode="api").text)
		_final(job_id)
		response = _progress(client_with_key_590, job_id)
		assert response.status_code == 286
		assert response.headers.get("HX-Trigger-After-Swap") == "credits-changed"
		assert "HX-Trigger" not in response.headers
