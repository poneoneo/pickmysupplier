"""Search page: start a live scrape, watch its offers arrive, retry with the other mode.

The scrape itself runs in :data:`job_manager`'s background threads. The page
polls ``/search/jobs/{id}/progress`` every 2 s: each answer carries the job's
status and only the offers stored since the last poll, appended at the bottom
of the table so rows already on screen never move. Every final answer is an
HTTP 286, which tells htmx to stop polling.
"""

import math
import threading
from collections import OrderedDict
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from sourcing_intel_cli.data_coverage import mark_missing_values
from sourcing_intel_cli.datasets import dataset_label, slugify
from sourcing_intel_cli.explore_data import load_products_with_suppliers
from sourcing_intel_cli.proxies_providers import DEFAULT_SCRAPE_MODE, SCRAPE_MODES, other_mode
from web.analytics.service import get_analytics, visit_id_of
from web.datasets_web import EXAMPLE_KEY, list_datasets
from web.jobs import MAX_PAGES, AlreadyRunning, Job, JobManager, ServerBusy
from web.keys import key_store
from web.rate_limit import SlidingWindowLimiter, client_key
from web.rendering import render
from web.routes.credits import INVALID_MESSAGE, QUOTA_MESSAGE, balance_state
from web.routes.explore import COLUMNS, offer_view
from web.sessions import require_csrf, session_id

router = APIRouter()

MAX_KEYWORDS = 200
MAX_FAILED_SESSIONS = 10_000
STOP_POLLING = 286

PAGES_ERROR = f"Pages must be a whole number from 1 to {MAX_PAGES}."
INTERRUPTED = "This search was interrupted (the server restarted). Any offers already collected are in Explore."
FAILED = "The search failed. Try again in a moment."
NOT_RETRYABLE = "Only a search the marketplace blocked can be retried in the other mode."
BLOCKED_REASON = "the marketplace answered with a captcha instead of results."
NO_PRODUCTS_REASON = "the pages came back, but no product could be read from them."
TOO_MANY_SEARCHES = "Too many searches from your connection — try again later."

# Started searches (new or retried) per client network: garbage keys must not
# keep the server's few scrape slots busy.
search_limiter = SlidingWindowLimiter(limit=20, window_seconds=3600)

# Modes that failed (blocked or no products) per session, most recently used last.
_failed_modes: OrderedDict[str, set[str]] = OrderedDict()
_failed_lock = threading.Lock()


def failed_modes(sid: str) -> set[str]:
	"""Modes that failed for this visitor during their visit.

	:param sid: session id
	:type sid: str
	:return: a copy of the set of failed ``SCRAPE_MODES`` keys
	:rtype: set[str]
	"""
	with _failed_lock:
		return set(_failed_modes.get(sid, ()))


def _record_outcome(sid: str, mode: str, failed: bool) -> None:
	"""Remember that a mode failed for this visitor (or forget it after a success).

	The registry is bounded: past ``MAX_FAILED_SESSIONS`` visitors, the least
	recently updated ones are forgotten.

	:param sid: session id
	:type sid: str
	:param mode: ``SCRAPE_MODES`` key
	:type mode: str
	:param failed: True if the mode failed, False if it just worked
	:type failed: bool
	:return: None
	:rtype: None
	"""
	with _failed_lock:
		modes = _failed_modes.get(sid)
		if failed:
			if modes is None:
				modes = _failed_modes[sid] = set()
			modes.add(mode)
			_failed_modes.move_to_end(sid)
			while len(_failed_modes) > MAX_FAILED_SESSIONS:
				_failed_modes.popitem(last=False)
		elif modes is not None:
			modes.discard(mode)


def failed_mode_of(job: Job) -> str:
	"""The mode a blocked / empty job failed in (the blocked mode the scraper reported, else the job's).

	:param job: a job in state ``blocked`` or ``no_products``
	:type job: Job
	:return: ``SCRAPE_MODES`` key
	:rtype: str
	"""
	if job.state == "blocked" and job.error_reason in SCRAPE_MODES:
		return job.error_reason
	return job.mode


def record_job_outcome(job: Job) -> None:
	"""Remember how a finished job went for its visitor (``JobManager``'s ``on_finish``).

	Runs when the job ends, whether or not its page is still polling.

	:param job: final snapshot of the job
	:type job: Job
	:return: None
	:rtype: None
	"""
	if job.state in ("blocked", "no_products"):
		_record_outcome(job.session_id, failed_mode_of(job), failed=True)
	elif job.state == "done":
		_record_outcome(job.session_id, job.mode, failed=False)
	_record_job_analytics(job)


def _record_job_analytics(job: Job) -> None:
	"""Record the measurement steps and incidents of a finished job (never raises).

	``first_page`` is recorded here, once, as soon as the job stored a page
	(``pages_done >= 1``), so it is kept even if the job then failed. Steps need
	the starting request's visit id; incidents carry no visitor data (a fixed
	phrase, the mode or the error category) and are always recorded.

	:param job: final snapshot of the job
	:type job: Job
	:return: None
	:rtype: None
	"""
	analytics = get_analytics()
	if job.pages_done >= 1:
		analytics.server_step(job.visit_id, "search", "first_page")
	if job.state == "done":
		analytics.server_step(job.visit_id, "search", "done")
	elif job.state == "blocked":
		analytics.server_step(job.visit_id, "search", "blocked")
		analytics.incident("search_blocked", "warning", failed_mode_of(job), "The marketplace blocked a live search")
	elif job.state == "failed":
		analytics.incident("search_failed", "error", job.mode, "A live search failed")
	elif job.state == "no_products":
		analytics.incident("search_failed", "error", job.mode, "No products in the pages read")
	elif job.state == "key_error":
		analytics.incident("key_refused", "warning", "search", f"ScrapingBee key refused ({job.error_reason})")


job_manager = JobManager(on_finish=record_job_outcome)
"""The server's only scrape registry (replaced by a fake-scraper one in tests)."""


def format_eta(seconds: int) -> str:
	"""Rough duration, e.g. ``40 s``, ``3 min``, ``1 h 15 min`` (minutes rounded up).

	:param seconds: duration in seconds
	:type seconds: int
	:return: display text
	:rtype: str
	"""
	if seconds < 60:
		return f"{int(seconds)} s"
	minutes = math.ceil(seconds / 60)
	hours, minutes = divmod(minutes, 60)
	if hours:
		return f"{hours} h {minutes} min" if minutes else f"{hours} h"
	return f"{minutes} min"


def parse_keywords(raw: str) -> tuple[str | None, str | None]:
	"""Validate the keywords field.

	:param raw: value as typed
	:type raw: str
	:return: ``(keywords, None)`` or ``(None, error message)``
	:rtype: tuple[str | None, str | None]
	"""
	keywords = raw.strip()
	if not keywords:
		return None, "Enter the keywords to search for, e.g. wireless earbuds."
	if len(keywords) > MAX_KEYWORDS:
		return None, f"Keep the keywords under {MAX_KEYWORDS} characters."
	return keywords, None


def parse_pages(raw: str) -> tuple[int | None, str | None]:
	"""Validate the number of pages (a whole number from 1 to ``MAX_PAGES``).

	:param raw: value as typed
	:type raw: str
	:return: ``(pages, None)`` or ``(None, error message)``
	:rtype: tuple[int | None, str | None]
	"""
	text = raw.strip()
	# Length first: int() of thousands of digits raises (and is slow).
	if not text.isdecimal() or len(text) > 3 or not 1 <= int(text) <= MAX_PAGES:
		return None, PAGES_ERROR
	return int(text), None


def parse_mode(raw: str) -> tuple[str | None, str | None]:
	"""Validate the scraping mode.

	:param raw: submitted value
	:type raw: str
	:return: ``(mode key, None)`` or ``(None, error message)``
	:rtype: tuple[str | None, str | None]
	"""
	if raw not in SCRAPE_MODES:
		return None, "Choose a scraping mode."
	return raw, None


def _modes(sid: str) -> list[dict]:
	"""The mode choices, with what each gains / lacks and whether it failed in this session.

	:param sid: session id
	:type sid: str
	:return: one dict per mode, in ``SCRAPE_MODES`` order
	:rtype: list[dict]
	"""
	failed = failed_modes(sid)
	return [
		{
			"key": key,
			"label": mode.label,
			"credits": mode.credits_per_page,
			"products": mode.products_per_page,
			"gains": mode.gains,
			"lacks": mode.lacks,
			"failed": key in failed,
		}
		for key, mode in SCRAPE_MODES.items()
	]


def _estimate(mode_key: str, pages: int, used: int | None = None, maximum: int | None = None) -> dict:
	"""Expected products, duration and cost of a search, and the credits used after it.

	Credits are shown consumed, like the ScrapingBee dashboard (``used / max``).

	:param mode_key: ``SCRAPE_MODES`` key
	:type mode_key: str
	:param pages: number of pages
	:type pages: int
	:param used: credits consumed before the search, None if unknown
	:type used: int | None
	:param maximum: the key's allowance, None if unknown
	:type maximum: int | None
	:return: template values for ``_search_estimate.html``
	:rtype: dict
	"""
	mode = SCRAPE_MODES[mode_key]
	cost = pages * mode.credits_per_page
	return {
		"products": pages * mode.products_per_page,
		"duration": format_eta(pages * mode.seconds_per_page),
		"cost": cost,
		"used_after": None if used is None or maximum is None else used + cost,
		"maximum": maximum,
		"over": used is not None and maximum is not None and used + cost > maximum,
	}


def _page_context(sid: str, form: dict | None = None) -> dict:
	"""Everything ``search.html`` needs (no ScrapingBee call: the estimate loads itself).

	:param sid: session id
	:type sid: str
	:param form: values to put back in the form
	:type form: dict | None
	:return: template values
	:rtype: dict
	"""
	form = {"keywords": "", "mode": DEFAULT_SCRAPE_MODE, "pages": "1", **(form or {})}
	mode_key = form["mode"] if form["mode"] in SCRAPE_MODES else DEFAULT_SCRAPE_MODE
	pages, _ = parse_pages(str(form["pages"]))
	return {
		"modes": _modes(sid),
		"form": form,
		"checked_mode": mode_key,
		"has_key": key_store.get(sid) is not None,
		"estimate": _estimate(mode_key, pages or 1),
		"estimate_error": None,
		"columns": [label for _, label in COLUMNS],
		"errors": {},
	}


@router.get("/search", response_class=HTMLResponse)
def search_page(request: Request, sid: str = Depends(session_id)) -> HTMLResponse:
	"""Search form; picks up the polling of a search still running for this visitor.

	:param request: current request
	:type request: Request
	:param sid: session id
	:type sid: str
	:return: the page
	:rtype: HTMLResponse
	"""
	context = _page_context(sid)
	running = job_manager.latest(sid)
	if running is not None and running.state == "running":
		# Rows are not rendered here: the first poll (shown=0) brings them all.
		context.update(_status_context(running, rows=[], shown=0, seen=0, sid=sid), initial=True)
		context["form"].update(keywords=running.keywords, mode=running.mode, pages=str(running.pages))
		context["checked_mode"] = running.mode
	return render(request, "search.html", nav_active="search", **context)


@router.get("/search/estimate", response_class=HTMLResponse)
def estimate(request: Request, mode: str = DEFAULT_SCRAPE_MODE, pages: str = "1", sid: str = Depends(session_id)) -> HTMLResponse:
	"""Products, duration and credits of a search, and the credits used once it has run.

	The balance comes from ScrapingBee through the credits route's limiter; it
	is left out without a key or when it cannot be read.

	:param request: current request
	:type request: Request
	:param mode: ``SCRAPE_MODES`` key (unknown: the default mode)
	:type mode: str
	:param pages: number of pages, as typed
	:type pages: str
	:param sid: session id
	:type sid: str
	:return: estimate fragment
	:rtype: HTMLResponse
	"""
	mode_key = mode if mode in SCRAPE_MODES else DEFAULT_SCRAPE_MODE
	count, error = parse_pages(pages)
	if error is not None:
		return render(request, "_search_estimate.html", estimate=None, estimate_error=error)
	used = maximum = None
	key = key_store.get(sid)
	if key is not None:
		state = balance_state(request, key)
		if state["state"] == "ok":
			used, maximum = state["used"], state["maximum"]
	return render(request, "_search_estimate.html", estimate=_estimate(mode_key, count, used, maximum), estimate_error=None)


def _start_response(
	request: Request,
	sid: str,
	form: dict,
	errors: dict | None = None,
	message: str | None = None,
	job: Job | None = None,
	interrupted: bool = False,
	previous: dict | None = None,
) -> HTMLResponse:
	"""Answer a start / retry request: the new job's progress block, or why it did not start.

	htmx requests get a fragment for ``#job-area`` (field errors swapped out of
	band) when a job started or the retried one is gone; any other refusal
	(field errors, no key, already running, busy, limit…) is retargeted to
	``#search-message``, so the search already on screen (its live table, its
	polling, its Retry form) is never wiped. Plain form posts get the whole
	page, with the visitor's running search if there is one.

	:param request: current request
	:type request: Request
	:param sid: session id
	:type sid: str
	:param form: submitted values, put back in the form
	:type form: dict
	:param errors: field name -> error message
	:type errors: dict | None
	:param message: a message instead of a job (no key, already running, busy…)
	:type message: str | None
	:param job: the started job
	:type job: Job | None
	:param interrupted: the message says the job is gone (adds a link to Explore)
	:type interrupted: bool
	:param previous: for a retry, the failed attempt's kept offers (``count``,
		``mode_label``, ``url``), linked above the new table
	:type previous: dict | None
	:return: fragment or page
	:rtype: HTMLResponse
	"""
	context = _page_context(sid, form)
	context.update(errors=errors or {}, message=message, interrupted=interrupted, initial=True, previous=previous)
	if job is not None:
		context.update(_status_context(job, rows=[], shown=0, seen=0, sid=sid))
	refused = job is None and not interrupted
	if request.headers.get("HX-Request") == "true":
		if refused:
			response = render(request, "_search_message.html", oob=True, **context)
			response.headers["HX-Retarget"] = "#search-message"
			response.headers["HX-Reswap"] = "innerHTML"
			return response
		return render(request, "_search_result.html", oob=True, **context)
	if refused:
		running = job_manager.latest(sid)
		if running is not None and running.state == "running":
			context.update(_status_context(running, rows=[], shown=0, seen=0, sid=sid))
	return render(request, "search.html", nav_active="search", **context)


def _launch(
	request: Request,
	sid: str,
	form: dict,
	keywords: str,
	mode: str,
	pages: int,
	dataset_suffix: str | None = None,
	previous: dict | None = None,
) -> HTMLResponse:
	"""Start a job with the visitor's key and answer with its progress block.

	:param request: current request
	:type request: Request
	:param sid: session id
	:type sid: str
	:param form: submitted values
	:type form: dict
	:param keywords: validated keywords
	:type keywords: str
	:param mode: validated mode
	:type mode: str
	:param pages: validated page count
	:type pages: int
	:param dataset_suffix: gives the search its own dataset (see ``JobManager.start``)
	:type dataset_suffix: str | None
	:param previous: kept offers of the attempt being retried (see ``_start_response``)
	:type previous: dict | None
	:return: fragment or page
	:rtype: HTMLResponse
	"""
	key = key_store.get(sid)
	if key is None:
		return _start_response(request, sid, form, message="Add your ScrapingBee key first (Add my key, top right).")
	client = client_key(request.client.host if request.client else None)
	if not search_limiter.has_room(client):
		get_analytics().incident("rate_limited", "info", request.url.path, "Search limit reached")
		return _start_response(request, sid, form, message=TOO_MANY_SEARCHES)
	try:
		job = job_manager.start(
			sid, keywords, mode, pages, key, dataset_suffix=dataset_suffix, visit_id=visit_id_of(request)
		)
	except AlreadyRunning:
		return _start_response(request, sid, form, message="A search is already running for you.")
	except ServerBusy:
		return _start_response(request, sid, form, message="Server busy, try again in a minute.")
	except ValueError:
		return _start_response(request, sid, form, message=FAILED)
	# Only started searches count: a refused one (busy, already running) costs nothing.
	search_limiter.record(client)
	return _start_response(request, sid, form, job=job, previous=previous)


@router.post("/search", response_class=HTMLResponse, dependencies=[Depends(require_csrf)])
def start_search(
	request: Request,
	keywords: str = Form(""),
	mode: str = Form(""),
	pages: str = Form("1"),
	sid: str = Depends(session_id),
) -> HTMLResponse:
	"""Validate the form and start a background search.

	:param request: current request
	:type request: Request
	:param keywords: keywords as typed
	:type keywords: str
	:param mode: ``SCRAPE_MODES`` key
	:type mode: str
	:param pages: number of pages, as typed
	:type pages: str
	:param sid: session id
	:type sid: str
	:return: progress block, or the form's errors (always 200)
	:rtype: HTMLResponse
	"""
	form = {"keywords": keywords[: MAX_KEYWORDS + 50], "mode": mode, "pages": pages[:10]}
	clean_keywords, keywords_error = parse_keywords(keywords)
	clean_mode, mode_error = parse_mode(mode)
	clean_pages, pages_error = parse_pages(pages)
	errors = {k: v for k, v in {"keywords": keywords_error, "mode": mode_error, "pages": pages_error}.items() if v}
	if errors:
		return _start_response(request, sid, form, errors=errors)
	return _launch(request, sid, form, clean_keywords, clean_mode, clean_pages)


@router.post("/search/retry", response_class=HTMLResponse, dependencies=[Depends(require_csrf)])
def retry_search(request: Request, job_id: str = Form("", max_length=64), sid: str = Depends(session_id)) -> HTMLResponse:
	"""Run a blocked (or empty) search again, same keywords and pages, in the other mode.

	The retry gets its own dataset (named after its mode), so the offers the
	failed attempt already paid for stay in theirs. Only this session's
	``blocked`` / ``no_products`` jobs can be retried, and only while the
	other mode has not failed in this session too.

	:param request: current request
	:type request: Request
	:param job_id: the failed job
	:type job_id: str
	:param sid: session id
	:type sid: str
	:return: the new job's progress block, or why it did not start (always 200)
	:rtype: HTMLResponse
	"""
	job = job_manager.get(sid, job_id)
	if job is None:
		return _start_response(request, sid, {}, message=INTERRUPTED, interrupted=True)
	form = {"keywords": job.keywords, "mode": job.mode, "pages": str(job.pages)}
	if job.state not in ("blocked", "no_products"):
		return _start_response(request, sid, form, message=NOT_RETRYABLE)
	mode = other_mode(failed_mode_of(job))
	if mode in failed_modes(sid):
		message = f"{SCRAPE_MODES[mode].label} mode already failed in this session too. Try again later, or see the example."
		return _start_response(request, sid, form, message=message)
	form["mode"] = mode
	previous = None
	if job.pages_done >= 1:
		previous = {"count": job.products, "mode_label": SCRAPE_MODES[job.mode].label, "url": _dataset_url(sid, job)}
	suffix = slugify(SCRAPE_MODES[mode].label).lower()
	return _launch(request, sid, form, job.keywords, mode, job.pages, dataset_suffix=suffix, previous=previous)


def _dataset_url(sid: str, job: Job) -> str:
	"""Explore link to a job's dataset, under the key Explore lists it with.

	:param sid: session id
	:type sid: str
	:param job: the job
	:type job: Job
	:return: ``/explore?dataset=…``
	:rtype: str
	"""
	target = job.db_path.resolve()
	key = next((k for k, path in list_datasets(sid).items() if path.resolve() == target), dataset_label(job.db_path))
	return "/explore?" + urlencode({"dataset": key})


def _status_context(job: Job, rows: list[dict], shown: int, seen: int, sid: str) -> dict:
	"""Template values describing a job's progress or final state.

	:param job: job snapshot
	:type job: Job
	:param rows: offers to append (those after ``shown``)
	:type rows: list[dict]
	:param shown: offers already on screen before this answer
	:type shown: int
	:param seen: ``pages_done`` at the previous poll
	:type seen: int
	:param sid: session id
	:type sid: str
	:return: template values for ``_job_progress.html``
	:rtype: dict
	"""
	mode = SCRAPE_MODES[job.mode]
	total = shown + len(rows)
	context: dict = {
		"job": job,
		"mode_label": mode.label,
		"rows": rows,
		"new_rows": len(rows),
		"total_rows": total,
		"next_url": f"/search/jobs/{job.id}/progress?" + urlencode({"shown": total, "seen": job.pages_done}),
		"current_page": min(job.pages_done + 1, job.pages),
		"eta": None if job.seconds_left is None else format_eta(job.seconds_left),
		"explore_url": _dataset_url(sid, job) if job.pages_done >= 1 else None,
		"example_url": "/explore?" + urlencode({"dataset": EXAMPLE_KEY}),
	}
	if job.state in ("blocked", "no_products"):
		failed_key = failed_mode_of(job)
		failed = SCRAPE_MODES[failed_key]
		other = SCRAPE_MODES[other_mode(failed_key)]
		pages_billed = job.pages_done + 1
		context.update(
			failed_label=failed.label,
			reason=BLOCKED_REASON if job.state == "blocked" else NO_PRODUCTS_REASON,
			stopped_page=pages_billed,
			spent=pages_billed * failed.credits_per_page,
			other=other,
			other_failed=other.key in failed_modes(sid),
		)
	elif job.state == "key_error":
		context["key_message"] = QUOTA_MESSAGE if job.error_reason == "quota" else INVALID_MESSAGE
	return context


@router.get("/search/jobs/{job_id}/progress", response_class=HTMLResponse)
def progress(
	request: Request,
	job_id: str,
	shown: int = 0,
	seen: int = 0,
	sid: str = Depends(session_id),
) -> HTMLResponse:
	"""Status of a job plus the offers stored since the last poll.

	:param request: current request
	:type request: Request
	:param job_id: job id
	:type job_id: str
	:param shown: offers already in the table
	:type shown: int
	:param seen: ``pages_done`` at the previous poll
	:type seen: int
	:param sid: session id
	:type sid: str
	:return: status block and out-of-band rows; HTTP 286 once the job is over
		(or unknown to this session), which stops the polling
	:rtype: HTMLResponse
	"""
	job = job_manager.get(sid, job_id)
	if job is None:
		response = render(request, "_job_progress.html", interrupted=True, message=INTERRUPTED, initial=False)
		response.status_code = STOP_POLLING
		return response
	rows: list[dict] = []
	shown = max(shown, 0)
	# Until the job's first page with products is stored, job.db_path may still
	# hold a previous search with the same keywords: read nothing before that.
	offer_count = supplier_count = 0
	if job.pages_done >= 1:
		offers = mark_missing_values(load_products_with_suppliers(job.db_path))
		if not offers.empty:
			rows = [offer_view(row, show_verified=False) for _, row in offers.iloc[shown:].iterrows()]
			offer_count, supplier_count = len(offers), offers["supplier_name"].nunique()
	context = _status_context(job, rows, shown, seen, sid)
	context.update(offer_count=offer_count, supplier_count=supplier_count)
	response = render(request, "_job_progress.html", initial=False, **context)
	if job.state != "running":
		# After the swap: the estimate skips refreshes while a running job is on
		# screen, and that element is only gone once this answer is swapped in.
		response.headers["HX-Trigger-After-Swap"] = "credits-changed"
		response.status_code = STOP_POLLING
	elif job.pages_done > seen:
		response.headers["HX-Trigger"] = "credits-changed"
	return response
