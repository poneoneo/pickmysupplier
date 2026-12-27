"""Tests for the pure parts of proxies_providers.py — no network/browser calls.

The rest talks to the real ScrapingBee REST API and isn't unit-testable
without network access.
"""

from __future__ import annotations

import pytest

from sourcing_intel_cli.proxies_utils import results_page_urls, urls_pusher
from sourcing_intel_cli.proxies_providers import (
	SCRAPE_MODES,
	other_mode,
	TARGET_COUNTRY,
	ScrapingBeeKeyError,
	TargetSiteBlockedError,
	is_blocked_page,
	_resolve_scrapingbee_key,
	_fetch_via_scrapingbee,
	_collect_html_pages,
	ScrapingBeeProxyProvider,
)
from sourcing_intel_cli import proxies_providers


class TestResolveScrapingbeeKey:
	def test_uses_visitor_key_when_provided(self):
		assert _resolve_scrapingbee_key("visitor-key", "owner-key") == "visitor-key"

	def test_falls_back_to_owner_key_when_visitor_key_is_none(self):
		assert _resolve_scrapingbee_key(None, "owner-key") == "owner-key"

	def test_falls_back_to_owner_key_when_visitor_key_is_empty_string(self):
		assert _resolve_scrapingbee_key("", "owner-key") == "owner-key"


class _StubResponse:
	def __init__(self, status: int, text: str = ""):
		self.status = status
		self.ok = status < 400
		self._text = text

	def text(self):
		return self._text


class _StubAPIRequest:
	def __init__(self, response: _StubResponse):
		self._response = response
		self.last_params = None

	def get(self, url, params=None, timeout=None):
		self.last_params = params
		return self._response


class TestFetchViaScrapingbee:
	def test_uses_provided_api_key(self):
		stub = _StubAPIRequest(_StubResponse(200, "<html></html>"))
		_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert stub.last_params["api_key"] == "my-key"

	def test_pins_country_premium_proxy_without_js(self):
		# The target is the site's product search API (JSON), so no JS
		# rendering: 10 credits/page with premium, vs 75 for the stealth
		# proxy the HTML results page needed (measured 2026-11-18). Premium
		# is required for country_code, which keeps prices in USD.
		stub = _StubAPIRequest(_StubResponse(200))
		_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert stub.last_params["country_code"] == TARGET_COUNTRY
		assert stub.last_params["premium_proxy"] == "true"
		assert stub.last_params["render_js"] == "false"
		assert "stealth_proxy" not in stub.last_params

	def test_429_raises_key_error(self):
		# Quota exceeded on an otherwise-valid key.
		stub = _StubAPIRequest(_StubResponse(429))
		with pytest.raises(ScrapingBeeKeyError):
			_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")

	def test_401_raises_key_error(self):
		# Invalid/revoked/terminated key — a real case observed against the
		# live ScrapingBee API (distinct from 429's "valid key, no credits
		# left"), and previously fell through to the generic "not ok, skip
		# this page" path silently for every page, ending the scrape with
		# zero pages and no indication to the user that the key was the
		# problem.
		stub = _StubAPIRequest(_StubResponse(401))
		with pytest.raises(ScrapingBeeKeyError):
			_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")

	def test_429_reason_is_quota(self):
		stub = _StubAPIRequest(_StubResponse(429))
		with pytest.raises(ScrapingBeeKeyError) as exc_info:
			_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert exc_info.value.reason == "quota"

	def test_401_with_monthly_limit_body_reason_is_quota(self):
		# Real body observed 2026-11-18 on a free key that had used its
		# 1000 calls: ScrapingBee answers 401, not 429, for an exhausted
		# quota — the visitor used to be told their key was "invalid".
		stub = _StubAPIRequest(
			_StubResponse(401, '{"message":"Monthly API calls limit reached: 1000"}')
		)
		with pytest.raises(ScrapingBeeKeyError) as exc_info:
			_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert exc_info.value.reason == "quota"

	def test_401_with_other_body_reason_is_invalid(self):
		stub = _StubAPIRequest(_StubResponse(401, '{"message":"Invalid api key"}'))
		with pytest.raises(ScrapingBeeKeyError) as exc_info:
			_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert exc_info.value.reason == "invalid"

	def test_other_failure_status_returns_response_not_ok(self):
		stub = _StubAPIRequest(_StubResponse(500))
		response = _fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert response.ok is False

	def test_success_returns_response_text(self):
		stub = _StubAPIRequest(_StubResponse(200, "<html>ok</html>"))
		response = _fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert response.ok is True
		assert response.text() == "<html>ok</html>"


class _SequentialStubAPIRequest:
	"""Returns a different stubbed response for each successive `.get()` call."""

	def __init__(self, responses):
		self._responses = list(responses)
		self.urls_requested = []

	def get(self, url, params=None, timeout=None):
		self.urls_requested.append(url)
		return self._responses[len(self.urls_requested) - 1]


class _NoOpProgress:
	def start_task(self, task):
		pass

	def update(self, task, advance):
		pass


class TestCollectHtmlPages:
	def test_collects_html_from_each_successful_page(self):
		stub = _SequentialStubAPIRequest(
			[_StubResponse(200, "<html>page1</html>"), _StubResponse(200, "<html>page2</html>")]
		)
		pages = _collect_html_pages(
			stub, "https://endpoint.example", "my-key", "wireless earbuds", 2, _NoOpProgress(), task=None
		)
		assert pages == ["<html>page1</html>", "<html>page2</html>"]

	def test_skips_failed_pages_without_raising(self):
		stub = _SequentialStubAPIRequest([_StubResponse(500), _StubResponse(200, "<html>page2</html>")])
		pages = _collect_html_pages(
			stub, "https://endpoint.example", "my-key", "wireless earbuds", 2, _NoOpProgress(), task=None
		)
		assert pages == ["<html>page2</html>"]

	def test_two_calls_do_not_share_state(self):
		# Regression test: this loop used to accumulate into a module-global
		# list (`HTML_PAGE_RESULT`) shared by every call — a second scrape
		# (a different site visitor, running concurrently) would see the
		# first scrape's pages mixed into its own results. Each call must
		# return its own independent list.
		first_stub = _SequentialStubAPIRequest([_StubResponse(200, "<html>first</html>")])
		first_pages = _collect_html_pages(
			first_stub, "https://endpoint.example", "my-key", "thinkpad", 1, _NoOpProgress(), task=None
		)

		second_stub = _SequentialStubAPIRequest([_StubResponse(200, "<html>second</html>")])
		second_pages = _collect_html_pages(
			second_stub, "https://endpoint.example", "my-key", "wireless earbuds", 1, _NoOpProgress(), task=None
		)

		assert first_pages == ["<html>first</html>"]
		assert second_pages == ["<html>second</html>"]


# Trimmed from a real ScrapingBee response (2026-11-18, premium proxy + JS):
# HTTP 200, billed 25 credits, but the page is the target site's slider
# captcha instead of search results.
CAPTCHA_PAGE = (
	"<html><head><title>Captcha Interception</title></head><body>"
	'<div class="punish-page">Sorry, we have detected unusual traffic from your network.</div>'
	'<script src="/trade/search/_____tmd_____/punish?x5secdata=abc"></script>'
	"</body></html>"
)


class TestIsBlockedPage:
	def test_detects_captcha_title(self):
		assert is_blocked_page(CAPTCHA_PAGE) is True

	def test_detects_punish_path_without_title(self):
		html = '<html><body><script src="/x/_____tmd_____/punish?y=1"></script></body></html>'
		assert is_blocked_page(html) is True

	def test_normal_page_is_not_blocked(self):
		assert is_blocked_page("<html><head><title>Wireless earbuds</title></head></html>") is False


class TestCollectHtmlPagesStopsWhenBlocked:
	def test_captcha_on_first_page_stops_before_spending_more_credits(self):
		# Every page costs credits even when it's a captcha — stop at the
		# first one instead of paying for pages 2..N that will be blocked too.
		stub = _SequentialStubAPIRequest(
			[_StubResponse(200, CAPTCHA_PAGE)] + [_StubResponse(200, "<html>ok</html>")] * 4
		)
		with pytest.raises(TargetSiteBlockedError):
			_collect_html_pages(
				stub, "https://endpoint.example", "my-key", "wireless earbuds", 5, _NoOpProgress(), task=None
			)
		assert len(stub.urls_requested) == 1


class TestUrlsPusher:
	def test_targets_the_product_search_api_one_url_per_page(self):
		urls = list(urls_pusher("wireless earbuds", 3))
		assert len(urls) == 3
		assert all("/search/api/proTextSearch?" in url for url in urls)
		assert [url.split("page=")[1] for url in urls] == ["1", "2", "3"]

	def test_encodes_keywords_and_asks_for_usd(self):
		url = next(urls_pusher("led strip & bulbs", 1))
		assert "query=led+strip+%26+bulbs" in url
		# Measured 2026-11-18: without it, prices come back in the proxy
		# exit node's currency (EUR, GBP...).
		assert "currency=USD" in url


class _RecordingStubAPIRequest:
	"""Records the ScrapingBee params of every call, returns `responses` in order."""

	def __init__(self, responses):
		self._responses = list(responses)
		self.calls = []

	def get(self, url, params=None, timeout=None):
		self.calls.append(params)
		return self._responses[len(self.calls) - 1]


class TestScrapeModes:
	def test_two_modes_with_their_measured_cost(self):
		# Measured 2026-11/12 with real calls: search API = premium proxy
		# without JS (10 credits/page), results page = stealth proxy + JS
		# (75 credits/page).
		assert SCRAPE_MODES["api"].credits_per_page == 10
		assert SCRAPE_MODES["html"].credits_per_page == 75

	def test_other_mode(self):
		assert other_mode("api") == "html"
		assert other_mode("html") == "api"

	def test_html_mode_uses_stealth_proxy_with_js(self):
		stub = _StubAPIRequest(_StubResponse(200))
		_fetch_via_scrapingbee(
			stub, "https://endpoint.example", "my-key", "https://target.example", mode="html"
		)
		assert stub.last_params["stealth_proxy"] == "true"
		assert stub.last_params["render_js"] == "true"
		assert stub.last_params["country_code"] == TARGET_COUNTRY
		assert "premium_proxy" not in stub.last_params

	def test_collect_uses_the_mode_urls(self):
		stub = _RecordingStubAPIRequest([_StubResponse(200, "<html>p1</html>")] * 2)
		_collect_html_pages(
			stub, "https://endpoint.example", "my-key", "wireless earbuds", 2, _NoOpProgress(), task=None, mode="html"
		)
		targets = [call["url"] for call in stub.calls]
		assert all("/trade/search?" in url for url in targets)
		assert all(call["stealth_proxy"] == "true" for call in stub.calls)

	def test_blocked_error_says_which_mode_was_blocked(self):
		stub = _RecordingStubAPIRequest([_StubResponse(200, CAPTCHA_PAGE)])
		with pytest.raises(TargetSiteBlockedError) as exc_info:
			_collect_html_pages(
				stub, "https://endpoint.example", "my-key", "earbuds", 3, _NoOpProgress(), task=None, mode="api"
			)
		assert exc_info.value.mode == "api"
		assert len(stub.calls) == 1


class TestResultsPageUrls:
	def test_one_results_page_url_per_page(self):
		urls = list(results_page_urls("wireless earbuds", 3))
		assert all(url.startswith("https://www.alibaba.com/trade/search?") for url in urls)
		assert [url.split("page=")[1] for url in urls] == ["1", "2", "3"]

	def test_encodes_keywords(self):
		assert "keywords=led+strip+%26+bulbs" in next(results_page_urls("led strip & bulbs", 1))


class TestOnPageCallback:
	def test_on_page_called_per_page_in_order(self):
		seen = []
		stub = _SequentialStubAPIRequest([_StubResponse(200, "<html>1</html>"), _StubResponse(200, "<html>2</html>")])
		_collect_html_pages(
			stub, "e", "k", "earbuds", 2, _NoOpProgress(), None, mode="html",
			on_page=lambda n, h: seen.append((n, h)),
		)
		assert seen == [(1, "<html>1</html>"), (2, "<html>2</html>")]

	def test_pages_handed_to_on_page_are_not_kept_in_memory(self):
		stub = _SequentialStubAPIRequest([_StubResponse(200, "<html>1</html>"), _StubResponse(200, "<html>2</html>")])
		kept = _collect_html_pages(
			stub, "e", "k", "earbuds", 2, _NoOpProgress(), None, mode="html", on_page=lambda n, h: None,
		)
		assert kept == []

	def test_without_on_page_every_page_is_returned(self):
		stub = _SequentialStubAPIRequest([_StubResponse(200, "<html>1</html>"), _StubResponse(200, "<html>2</html>")])
		kept = _collect_html_pages(stub, "e", "k", "earbuds", 2, _NoOpProgress(), None, mode="html")
		assert kept == ["<html>1</html>", "<html>2</html>"]

	def test_captcha_on_page_2_after_page_1_was_delivered(self):
		seen = []
		stub = _SequentialStubAPIRequest([_StubResponse(200, "<html>1</html>"), _StubResponse(200, CAPTCHA_PAGE)])
		with pytest.raises(TargetSiteBlockedError):
			_collect_html_pages(
				stub, "e", "k", "earbuds", 2, _NoOpProgress(), None, mode="html",
				on_page=lambda n, h: seen.append(n),
			)
		assert seen == [1]

	def test_skipped_failed_page_does_not_trigger_on_page(self):
		seen = []
		stub = _SequentialStubAPIRequest([_StubResponse(500), _StubResponse(200, "<html>2</html>")])
		_collect_html_pages(
			stub, "e", "k", "earbuds", 2, _NoOpProgress(), None, mode="html",
			on_page=lambda n, h: seen.append(n),
		)
		assert seen == [2]

	def test_on_page_exception_propagates_and_stops(self):
		stub = _SequentialStubAPIRequest([_StubResponse(200, "<html>1</html>")] * 2)

		def boom(n, h):
			raise ValueError("disk full")

		with pytest.raises(ValueError):
			_collect_html_pages(stub, "e", "k", "earbuds", 2, _NoOpProgress(), None, on_page=boom)
		assert len(stub.urls_requested) == 1

	def test_every_mode_has_seconds_per_page(self):
		assert all(m.seconds_per_page > 0 for m in SCRAPE_MODES.values())

	def test_page_durations_match_the_measurements(self):
		# Results page measured at 37 s and 17 s (2026-12-27), rounded up; the API one is unmeasured.
		assert SCRAPE_MODES["html"].seconds_per_page == 40
		assert SCRAPE_MODES["api"].seconds_per_page == 15


class _FakePlaywright:
	class request:
		@staticmethod
		def new_context():
			return _FakeContext()

	def stop(self):
		pass


class _FakeContext:
	def dispose(self):
		pass


class _FakeSyncPlaywright:
	def start(self):
		return _FakePlaywright()


class TestSyncScraperWriting:
	def _patch(self, monkeypatch):
		writes = []
		monkeypatch.setattr(proxies_providers, "sync_playwright", lambda: _FakeSyncPlaywright())
		monkeypatch.setattr(proxies_providers, "write_to_disk", lambda d, pages: writes.append((d, pages)))

		def fake_collect(*args, on_page=None, **kwargs):
			if on_page:
				on_page(1, "<html>1</html>")
			return ["<html>1</html>"]

		monkeypatch.setattr(proxies_providers, "_collect_html_pages", fake_collect)
		return writes

	def test_without_on_page_writes_to_disk_at_the_end(self, monkeypatch):
		writes = self._patch(monkeypatch)
		ScrapingBeeProxyProvider.sync_scraper(save_in="d", key_words="x", page_results=1, api_key="k")
		assert writes == [("d", ["<html>1</html>"])]

	def test_with_on_page_never_writes_to_disk(self, monkeypatch):
		writes = self._patch(monkeypatch)
		seen = []
		ScrapingBeeProxyProvider.sync_scraper(
			save_in="d", key_words="x", page_results=1, api_key="k", on_page=lambda n, h: seen.append(n)
		)
		assert seen == [1]
		assert writes == []


class _FailingStubAPIRequest:
	"""Records the timeout it was given, then raises a Playwright error quoting the request URL."""

	def __init__(self, error_class_name: str = "TimeoutError", message: str = "Request timed out"):
		self.timeouts = []
		self._error_class_name = error_class_name
		self._message = message

	def get(self, url, params=None, timeout=None):
		import playwright.sync_api as pw

		self.timeouts.append(timeout)
		raise getattr(pw, self._error_class_name)(self._message)


_LEAKY_MESSAGE = (
	"Request context disposed / net::ERR_TIMED_OUT\n"
	"=== logs ===\n"
	"-> GET https://app.scrapingbee.com/api/v1/?api_key=SECRETKEY987654321&url=https%3A%2F%2Ftarget"
)


class TestRequestTimeout:
	def test_request_has_a_finite_timeout(self):
		stub = _StubAPIRequest(_StubResponse(200))
		stub.get = lambda url, params=None, timeout=None: setattr(stub, "timeout", timeout) or stub._response
		_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert proxies_providers.REQUEST_TIMEOUT_SECONDS == 240
		assert stub.timeout == proxies_providers.REQUEST_TIMEOUT_SECONDS * 1000

	def test_timeout_stops_the_collection_with_a_sanitized_error(self):
		stub = _FailingStubAPIRequest("TimeoutError")
		seen = []
		with pytest.raises(proxies_providers.ScrapeRequestError) as caught:
			_collect_html_pages(
				stub, "https://endpoint.example", "my-key", "earbuds", 3, _NoOpProgress(), task=None,
				on_page=lambda n, h: seen.append(n),
			)
		assert caught.value.timed_out is True
		assert str(caught.value) == "ScrapingBee request failed (TimeoutError)"
		assert stub.timeouts == [proxies_providers.REQUEST_TIMEOUT_SECONDS * 1000] and seen == []

	def test_other_playwright_error_is_not_a_timeout(self):
		stub = _FailingStubAPIRequest("Error", "net::ERR_CONNECTION_RESET")
		with pytest.raises(proxies_providers.ScrapeRequestError) as caught:
			_fetch_via_scrapingbee(stub, "https://endpoint.example", "my-key", "https://target.example")
		assert caught.value.timed_out is False
		assert str(caught.value) == "ScrapingBee request failed (Error)"

	def test_scrape_request_error_is_a_runtime_error(self):
		assert issubclass(proxies_providers.ScrapeRequestError, RuntimeError)

	@pytest.mark.parametrize("error_class_name", ["TimeoutError", "Error"])
	def test_playwright_error_quoting_the_key_never_leaks_it(self, error_class_name):
		import traceback

		key = "SECRETKEY987654321"
		stub = _FailingStubAPIRequest(error_class_name, _LEAKY_MESSAGE)
		with pytest.raises(proxies_providers.ScrapeRequestError) as caught:
			_fetch_via_scrapingbee(stub, "https://endpoint.example", key, "https://target.example")
		err = caught.value
		assert err.__context__ is None and err.__cause__ is None
		for text in (str(err), repr(err), repr(err.__context__), repr(err.__cause__), repr(err.args)):
			assert key not in text
		assert key not in "".join(traceback.format_exception(err))
