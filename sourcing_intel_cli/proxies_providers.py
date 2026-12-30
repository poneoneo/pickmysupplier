"""This script is responsible for scraping data from the Alibaba website.
It uses the Playwright library to navigate through multiple pages
extract HTML content,and save it to disk. The script defines
functions to handle asynchronous tasks,interact with
browser contexts, and gather data from the scraped HTML files.
Additionally, it utilizes loguru for logging purposes and decouple for
managing environment variables.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from loguru import logger
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright
from rich import print as rprint
from rich.progress import Progress, SpinnerColumn

from . import SCRAPINGBEE_API_KEY
from .html_to_disk import write_to_disk
from .proxies_utils import results_page_urls, urls_pusher

# Pinned to this ISO 3166-1 alpha-2 country for every request, so the target
# site always resolves the same currency (USD) from our exit IP's
# geolocation — see CLAUDE.md: prices used to come back in whatever currency
# the proxy's country uses (e.g. PLN from a Polish exit node), which
# `utils_scrapping.get_product_price` isn't guaranteed to parse.
TARGET_COUNTRY = "us"

# Upper bound for one ScrapingBee request. Stealth + JS results pages were
# measured up to ~142 s; without a limit (Playwright's `timeout=0`) a hung
# request held one of the site's few scrape slots until a restart. A timeout
# raises `ScrapeRequestError` (timed_out=True), which ends the scrape as a
# normal failure.
REQUEST_TIMEOUT_SECONDS = 240


def _resolve_scrapingbee_key(visitor_key: str | None, fallback_key: str) -> str:
	"""Pick which ScrapingBee API key to use for a scrape.

	:param visitor_key: The key a visitor typed into the Scraper page's
		optional field, if any.
	:type visitor_key: str | None
	:param fallback_key: The owner's key from `.env` (`SCRAPINGBEE_API_KEY`).
	:type fallback_key: str
	:return: `visitor_key` if non-empty, else `fallback_key`.
	:rtype: str
	"""
	return visitor_key or fallback_key


class ScrapingBeeKeyError(RuntimeError):
	"""Raised when ScrapingBee reports the API key can't be used right now.

	Covers both an exhausted quota and an invalid, revoked, or expired key.
	Without catching 401 too, a revoked/terminated key used to fail
	silently, one page at a time, via the generic "not ok, skip this page"
	path — ending the scrape with zero pages and no indication to the user
	that the key was the actual problem.

	:param message: Human-readable description, for the logs.
	:type message: str
	:param reason: `"quota"` (valid key, out of credits) or `"invalid"`
		(invalid, revoked, or expired key) — lets the UI tell the visitor
		which one it is instead of a vague "out of credits or invalid".
	:type reason: str
	"""

	def __init__(self, message: str, reason: str):
		super().__init__(message)
		self.reason = reason


class ScrapeRequestError(RuntimeError):
	"""Raised when a ScrapingBee request fails at network level (timeout, reset, ...).

	Replaces Playwright's own error, whose message quotes the request URL —
	and so the visitor's `api_key` query parameter. Its message only names
	the error type, and it is raised with no `__cause__` nor `__context__`,
	so no log line or traceback can carry the key.

	:param error_name: Class name of the original Playwright error.
	:type error_name: str
	:param timed_out: Whether the request hit `REQUEST_TIMEOUT_SECONDS`.
	:type timed_out: bool
	"""

	def __init__(self, error_name: str, timed_out: bool = False):
		super().__init__(f"ScrapingBee request failed ({error_name})")
		self.timed_out = timed_out


# Called with (1-based page number, raw page content) as soon as a page arrives.
PageCallback = Callable[[int, str], None]


@dataclass(frozen=True)
class ScrapeMode:
	"""One way of fetching search results, with its measured cost.

	:param key: Identifier ("api" or "html").
	:param label: Short name shown to visitors.
	:param credits_per_page: ScrapingBee credits billed per page (measured).
	:param products_per_page: Approximate products per page.
	:param seconds_per_page: Approximate wall-clock seconds one page takes,
		used for progress estimates (see each mode for its measurements).
	:param url_builder: `(keywords, pages) -> Iterator[str]` of target URLs.
	:param proxy_params: ScrapingBee parameters for this mode.
	:param gains: What this mode provides that the other doesn't.
	:param lacks: What this mode can't provide.
	"""

	key: str
	label: str
	credits_per_page: int
	products_per_page: int
	seconds_per_page: int
	url_builder: Callable[[str, int], Iterator[str]]
	proxy_params: dict = field(default_factory=dict)
	gains: str = ""
	lacks: str = ""


# Two routes to the same results, so a visitor can switch when the site
# blocks one: on 2026-12-20 the search API started answering every request
# (premium and stealth alike) with a captcha, while the HTML results page
# still worked in stealth mode. Costs measured with real calls.
SCRAPE_MODES: dict[str, ScrapeMode] = {
	"api": ScrapeMode(
		key="api",
		label="Search API",
		credits_per_page=10,
		products_per_page=40,
		# Not measured: since 2026-12-20 the search API answers with a captcha
		# (after about 3.5 s on 2026-12-27), so no successful page could be timed.
		seconds_per_page=15,
		url_builder=urls_pusher,
		# JSON, no JS to render. Premium because `country_code` needs it.
		proxy_params={"render_js": "false", "premium_proxy": "true"},
		gains="every rating (product, shipping, supplier service) and certification names",
		lacks="no supplier 'verified' badge",
	),
	"html": ScrapeMode(
		key="html",
		label="Results page",
		credits_per_page=75,
		products_per_page=60,
		# Measured on 2026-12-27 (real scrapes, 1 page, 60 products): 37 s, then
		# 17 s; the highest one rounded up to the next ten.
		seconds_per_page=40,
		url_builder=results_page_urls,
		# Only the stealth proxy gets past this page's captcha, and it
		# requires JS rendering.
		proxy_params={"render_js": "true", "stealth_proxy": "true"},
		gains="the supplier 'verified' badge",
		lacks="no product/shipping/supplier-service ratings or certification names",
	),
}


# Pre-selected on the Scraper page: the mode that worked most recently.
# 2026-12-26: the search API was captcha-blocked (even in stealth), the
# results page still worked in stealth mode.
DEFAULT_SCRAPE_MODE = "html"


def other_mode(mode: str) -> str:
	"""The scrape mode to suggest when `mode` fails.

	:param mode: A key of `SCRAPE_MODES`.
	:type mode: str
	:return: The other key.
	:rtype: str
	"""
	return "html" if mode == "api" else "api"


class TargetSiteBlockedError(RuntimeError):
	"""Raised when the target site answered with a captcha page instead of results.

	ScrapingBee still returns HTTP 200 for it and bills it like a real page
	(25 credits with premium proxy + JS rendering, measured 2026-11-18), so
	the scrape stops at the first one rather than paying for every
	remaining page only to get the same captcha back.

	:param message: Human-readable description, for the logs.
	:type message: str
	:param mode: The `SCRAPE_MODES` key that was blocked, so the app can
		suggest the other one.
	:type mode: str
	"""

	def __init__(self, message: str, mode: str = "api"):
		super().__init__(message)
		self.mode = mode


# Markers of the target site's anti-bot "punish" page, taken from a real
# captcha response (title "Captcha Interception", assets and redirect under
# a `_____tmd_____/punish` path).
_CAPTCHA_TITLE = re.compile(r"<title>[^<]*captcha[^<]*</title>", re.IGNORECASE)
_PUNISH_PATH = "_____tmd_____/punish"
# What ScrapingBee's 401 body says when the key is fine but its monthly
# call quota is used up (observed: "Monthly API calls limit reached: 1000").
_QUOTA_REACHED = re.compile(r"limit reached", re.IGNORECASE)


def is_blocked_page(html: str) -> bool:
	"""Whether `html` is the target site's captcha page rather than search results.

	:param html: The page HTML as returned by ScrapingBee.
	:type html: str
	:return: True if the page is a captcha/anti-bot interception page.
	:rtype: bool
	"""
	return bool(_CAPTCHA_TITLE.search(html)) or _PUNISH_PATH in html


def _fetch_via_scrapingbee(api_request, endpoint: str, api_key: str, url: str, mode: str = "api"):
	"""Fetch one page's HTML through the ScrapingBee REST API.

	Isolated from `ScrapingBeeProxyProvider.sync_scraper`'s Playwright
	setup/teardown so the api_key-resolution and quota-detection logic can
	be unit tested with a stubbed `api_request` (see
	`tests/test_proxies_providers.py`) instead of needing a real browser or
	network access.

	:param api_request: A Playwright `APIRequestContext` (or a stub exposing
		the same `.get(url, params=..., timeout=...)` -> response interface).
	:param endpoint: The ScrapingBee REST endpoint.
	:type endpoint: str
	:param api_key: The resolved ScrapingBee API key (visitor's own, or the
		owner's `.env` fallback — see `_resolve_scrapingbee_key`).
	:type api_key: str
	:param url: The target page URL to scrape.
	:type url: str
	:param mode: A `SCRAPE_MODES` key, which sets the proxy parameters.
	:type mode: str
	:raises ScrapingBeeKeyError: If ScrapingBee reports HTTP 429 or a 401
		whose body says the monthly limit is reached (`reason="quota"`), or
		any other HTTP 401 (`reason="invalid"`).
	:raises ScrapeRequestError: If the request itself fails (timeout after
		`REQUEST_TIMEOUT_SECONDS`, connection error), without the key.
	:return: The response object (`.ok`, `.status`, `.text()`).
	"""
	failure: tuple[str, bool] | None = None
	try:
		response = api_request.get(
			endpoint,
			params={
				"api_key": api_key,
				"url": url,
				**SCRAPE_MODES[mode].proxy_params,
				"country_code": TARGET_COUNTRY,
			},
			timeout=REQUEST_TIMEOUT_SECONDS * 1000,  # Playwright counts milliseconds
		)
	except PlaywrightError as e:
		# Keep only the error's type: its message quotes the URL, key included.
		failure = (type(e).__name__, isinstance(e, PlaywrightTimeoutError))
	if failure is not None:
		# Raised outside the `except` block so the original error isn't
		# attached as `__context__` (which `from None` would only hide).
		raise ScrapeRequestError(failure[0], timed_out=failure[1])
	if response.status == 429:
		raise ScrapingBeeKeyError(
			"The ScrapingBee key has run out of credits (HTTP 429).", reason="quota"
		)
	if response.status == 401:
		# ScrapingBee also uses 401 for an exhausted quota, not only for a
		# bad key — tell them apart by the body, or a visitor who simply
		# used up their credits is told their key is invalid.
		body = response.text()
		if _QUOTA_REACHED.search(body):
			raise ScrapingBeeKeyError(
				f"The ScrapingBee key has run out of credits (HTTP 401: {body[:200]}).",
				reason="quota",
			)
		raise ScrapingBeeKeyError(
			"The ScrapingBee key is invalid, expired, or revoked (HTTP 401).", reason="invalid"
		)
	return response


def _collect_html_pages(
	api_request,
	endpoint: str,
	api_key: str,
	key_words: str,
	page_results: int,
	progress,
	task,
	mode: str = "api",
	on_page: PageCallback | None = None,
) -> list[str]:
	"""Fetch every result page's HTML into a list local to this call.

	A local list instead of the old module-global `HTML_PAGE_RESULT` — two
	scrapes running at once (two different site visitors) used to share
	and clobber the same global list; each call now gets its own.

	:param api_request: A Playwright `APIRequestContext` (or a stub, see
		`tests/test_proxies_providers.py`).
	:param endpoint: The ScrapingBee REST endpoint.
	:type endpoint: str
	:param api_key: The resolved ScrapingBee API key.
	:type api_key: str
	:param key_words: The search term(s) for finding products.
	:type key_words: str
	:param page_results: The number of pages to scrape.
	:type page_results: int
	:param progress: The `rich.progress.Progress` bar to advance as pages complete.
	:param task: The `Progress` task id returned by `progress.add_task`.
	:param mode: A `SCRAPE_MODES` key: which URLs and proxy parameters to use.
	:type mode: str
	:param on_page: Called as `on_page(page_number, html)` (1-based, in URL
		order) right after each valid page, before the next is fetched. A
		page skipped for a failed HTTP status does not trigger it. An
		exception it raises stops the collection and propagates. Pages handed
		to it are not kept (the returned list stays empty).
	:type on_page: PageCallback | None
	:raises TargetSiteBlockedError: As soon as one page comes back as the
		target site's captcha page — no further page is requested.
	:return: Without `on_page`, the HTML content of every page that
		responded OK, in order; with `on_page`, an empty list.
	:rtype: list[str]
	"""
	html_pages: list[str] = []
	for page_number, url in enumerate(SCRAPE_MODES[mode].url_builder(key_words, page_results), start=1):
		logger.info(f"Loading page {url.split('page=')[1]} ({mode} mode) ... ")
		response = _fetch_via_scrapingbee(api_request, endpoint, api_key, url, mode=mode)
		if not response.ok:
			logger.warning(
				f"ScrapingBee request failed for page {url.split('page=')[1]} "
				f"(status {response.status}), skipping it."
			)
			continue
		logger.info(
			f"Returns the text representation of response body from page {url.split('page=')[1]} ... "
		)
		html = response.text()
		if is_blocked_page(html):
			raise TargetSiteBlockedError(
				f"The target site answered page {url.split('page=')[1]} with a captcha "
				f"({mode} mode); stopping before spending credits on the remaining pages.",
				mode=mode,
			)
		progress.start_task(task)
		if on_page is not None:
			# Handed over, not kept: a long scrape would otherwise hold every page in memory.
			on_page(page_number, html)
		else:
			html_pages.append(html)
		progress.update(task, advance=100 / page_results)
		logger.info(f"Closing the page {url.split('page=')[1]} ... ")
	return html_pages


class ScrapingBeeProxyProvider:
	SB_API_KEY = SCRAPINGBEE_API_KEY
	ENDPOINT = "https://app.scrapingbee.com/api/v1/"

	@classmethod
	def sync_scraper(
		cls,
		*,
		save_in: str,
		key_words: str,
		page_results: int,
		api_key: str | None = None,
		mode: str = "api",
		on_page: PageCallback | None = None,
	) -> None:
		"""
		Initiates synchronous scraping via the ScrapingBee API based on the provided keywords.

		ScrapingBee renders the target page server-side (JS execution included) and returns
		the resulting HTML in the response body, so no local browser navigation is needed —
		Playwright's request context is used purely as an HTTP client.

		:param save_in: The directory to store the raw HTML files.
		:type save_in: str
		:param key_words: The search term(s) for finding products on Alibaba.
		:type key_words: str
		:param page_results: The number of pages to scrape.
		:type page_results: int
		:param api_key: A visitor-supplied ScrapingBee key to use instead of the
			owner's `SCRAPINGBEE_API_KEY` from `.env`, if provided.
		:type api_key: str | None
		:param mode: A `SCRAPE_MODES` key — the search API or the HTML
			results page.
		:type mode: str
		:param on_page: If given, called as `on_page(page_number, html)` for
			each page as soon as it arrives (so a later captcha doesn't lose
			earlier pages); the caller then stores it and nothing is written
			to `save_in` at the end.
		:type on_page: PageCallback | None
		:return: None
		:rtype: None
		:raises RuntimeError: If no API key is set (neither `api_key` nor the
			owner's `.env` key).
		:raises ScrapingBeeKeyError: If ScrapingBee reports the resolved key
			is out of credits (HTTP 429) or invalid/revoked/expired (HTTP
			401) — callers should catch this before the generic
			`RuntimeError` to show a specific "your key isn't working"
			message rather than a generic scraping-failed one.
		:raises TargetSiteBlockedError: If the target site answers with a
			captcha page — also to be caught before `RuntimeError`.
		"""
		resolved_key = _resolve_scrapingbee_key(api_key, cls.SB_API_KEY)
		if resolved_key == "":
			rprint("[red]You need to set your  API key to use ScrapingBee proxies ... [/red]")
			raise RuntimeError("You need to set your ScrapingBee API key to use ScrapingBee proxies.")
		with Progress(
			SpinnerColumn(finished_text="[bold green]finished ✓[/bold green]"),
			*Progress.get_default_columns(),
			transient=True,
		) as progress:
			task = progress.add_task(
				"[green blink] Sync Scraping...",
				start=False,
			)
			playwright = sync_playwright().start()
			api_request = playwright.request.new_context()
			try:
				html_pages = _collect_html_pages(
					api_request,
					cls.ENDPOINT,
					resolved_key,
					key_words,
					page_results,
					progress,
					task,
					mode=mode,
					on_page=on_page,
				)
			finally:
				api_request.dispose()
				playwright.stop()
		if on_page is None:
			write_to_disk(save_in, html_pages)
