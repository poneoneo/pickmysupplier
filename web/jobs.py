"""Live scrapes run in background threads, ingested page by page.

Sync Playwright (used by the scraper) cannot run inside FastAPI's asyncio
loop, so each visitor's scrape runs in a small thread pool. Every result
page is parsed, quality-checked and written to the search's SQLite database
as soon as it arrives: if the target site blocks page 2, page 1's offers are
already stored. At most one running search per visitor and ``max_workers``
on the whole server.

A job's state lives in memory only (a container restart interrupts running
scrapes, which is acceptable); its data lives in
``sessions/<session_id>/db/``. The visitor's ScrapingBee key is handed to
the scraper and nothing else: it is never stored on a :class:`Job`, never
logged.

Callers get **snapshots** (copies taken under the lock) from ``start``,
``get``, ``latest`` and ``wait``, never the live object the worker thread
updates, so a snapshot is always internally consistent. Poll ``get`` for
progress; tests use ``wait(job_id, timeout)`` to block until a job ends.
"""

import dataclasses
import re
import secrets
import shutil
import threading
import time
import traceback
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from loguru import logger

from sourcing_intel_cli.datasets import DATASET_SUFFIX_SEP, DB_PREFIX, safe_child, slugify
from sourcing_intel_cli.ingest import ingest_page
from sourcing_intel_cli.proxies_providers import (
	SCRAPE_MODES,
	ScrapingBeeKeyError,
	ScrapingBeeProxyProvider,
	TargetSiteBlockedError,
)

JobState = Literal["running", "done", "blocked", "no_products", "key_error", "failed"]

MAX_WORKERS = 3
MAX_PAGES = 50
JOB_TTL_SECONDS = 48 * 3600
MAX_ENTRIES = 1_000
_SESSION_ID = re.compile(r"[0-9a-f]{12}")
_DATASET_SUFFIX = re.compile(r"[a-z0-9_]{1,16}")


class AlreadyRunning(RuntimeError):
	"""Raised when the visitor already has a running search."""


class ServerBusy(RuntimeError):
	"""Raised when the server already runs its maximum number of searches."""


class _NoProducts(Exception):
	"""Raised from the page callback to stop a scrape whose first delivered page has no product."""


@dataclass
class Job:
	"""State of one live scrape, as shown to its visitor (never holds the API key).

	:param id: random job id
	:type id: str
	:param session_id: owner's anonymous session id
	:type session_id: str
	:param keywords: search keywords as typed
	:type keywords: str
	:param slug: filesystem-safe form of the keywords
	:type slug: str
	:param mode: a ``SCRAPE_MODES`` key
	:type mode: str
	:param pages: number of result pages requested
	:type pages: int
	:param db_path: SQLite database the offers are written to
	:type db_path: Path
	:param started_at: start time (manager clock)
	:type started_at: float
	:param state: current state
	:type state: JobState
	:param pages_done: last page ingested (1-based), 0 before the first one
		with products (an empty first page stops the job as ``no_products``)
	:type pages_done: int
	:param products: products kept so far (after quality checks)
	:type products: int
	:param error_reason: blocked mode (``blocked``) or key problem
		(``key_error``: ``"quota"`` / ``"invalid"``), else None
	:type error_reason: str | None
	:param finished_at: end time (manager clock), None while running
	:type finished_at: float | None
	"""

	id: str
	session_id: str
	keywords: str
	slug: str
	mode: str
	pages: int
	db_path: Path
	started_at: float
	state: JobState = "running"
	pages_done: int = 0
	products: int = 0
	error_reason: str | None = None
	finished_at: float | None = None

	@property
	def seconds_left(self) -> int | None:
		"""Estimated seconds until the last page, from the mode's measured page time.

		:return: remaining pages times ``seconds_per_page``, or None once finished
		:rtype: int | None
		"""
		if self.state != "running":
			return None
		return max(self.pages - self.pages_done, 0) * SCRAPE_MODES[self.mode].seconds_per_page


def _scrub(text: str, secret: str) -> str:
	"""Remove every occurrence of a secret from a text meant for the logs.

	:param text: text that may contain the secret (e.g. a request URL)
	:type text: str
	:param secret: the value to hide
	:type secret: str
	:return: the text with the secret replaced by ``[key]``
	:rtype: str
	"""
	return text.replace(secret, "[key]") if secret else text


class JobManager:
	"""Thread-safe registry of background scrapes, bounded in time and size.

	:param max_workers: maximum number of scrapes running at once on the server
	:type max_workers: int
	:param scraper: callable with ``ScrapingBeeProxyProvider.sync_scraper``'s
		keyword signature (replaced by fakes in tests)
	:type scraper: Callable[..., None]
	:param sessions_root: folder holding every session's data
	:type sessions_root: Path
	:param clock: time source for ``started_at`` / ``finished_at`` and expiry
	:type clock: Callable[[], float]
	:param ttl_seconds: finished jobs older than this are forgotten
	:type ttl_seconds: float
	:param max_entries: registry size above which the oldest finished jobs are dropped
	:type max_entries: int
	:param on_finish: called with the final snapshot of every job, from the
		worker thread, before ``wait`` returns; its exceptions are logged and
		swallowed
	:type on_finish: Callable[[Job], None] | None
	"""

	def __init__(
		self,
		max_workers: int = MAX_WORKERS,
		scraper: Callable[..., None] = ScrapingBeeProxyProvider.sync_scraper,
		sessions_root: Path = Path("sessions"),
		clock: Callable[[], float] = time.time,
		ttl_seconds: float = JOB_TTL_SECONDS,
		max_entries: int = MAX_ENTRIES,
		on_finish: Callable[[Job], None] | None = None,
	) -> None:
		self._max_workers = max_workers
		self._scraper = scraper
		self._root = Path(sessions_root)
		self._clock = clock
		self._ttl = ttl_seconds
		self._max_entries = max_entries
		self._on_finish = on_finish
		self._lock = threading.Lock()
		self._jobs: OrderedDict[str, Job] = OrderedDict()
		self._finished: dict[str, threading.Event] = {}
		self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="scrape-job")

	def _prune(self, now: float) -> None:
		"""Drop expired finished jobs, then the oldest finished ones over the size cap (lock held).

		Running jobs are never dropped.

		:param now: current time
		:type now: float
		:return: None
		:rtype: None
		"""
		for job_id in [
			j.id for j in self._jobs.values()
			if j.finished_at is not None and now - j.finished_at > self._ttl
		]:
			self._forget(job_id)
		excess = len(self._jobs) - self._max_entries
		if excess > 0:
			for job_id in [j.id for j in self._jobs.values() if j.state != "running"][:excess]:
				self._forget(job_id)

	def _forget(self, job_id: str) -> None:
		"""Remove a job from the registry (lock held).

		:param job_id: job id
		:type job_id: str
		:return: None
		:rtype: None
		"""
		del self._jobs[job_id]
		self._finished.pop(job_id, None)

	def start(
		self,
		session_id: str,
		keywords: str,
		mode: str,
		pages: int,
		api_key: str,
		dataset_suffix: str | None = None,
	) -> Job:
		"""Register a scrape and run it in the background.

		The search's scraped-pages folder is emptied and its database deleted
		before the first page, so the same keywords always start fresh. A
		``dataset_suffix`` gives the search its own folder and database
		(``…_<slug>.<suffix>.sqlite``), so a retry leaves the first attempt's
		offers alone.

		:param session_id: visitor's session id (12 lowercase hex characters)
		:type session_id: str
		:param keywords: search keywords
		:type keywords: str
		:param mode: a ``SCRAPE_MODES`` key
		:type mode: str
		:param pages: number of result pages (1 to ``MAX_PAGES``)
		:type pages: int
		:param api_key: the visitor's ScrapingBee key, passed to the scraper only
		:type api_key: str
		:param dataset_suffix: optional suffix (``[a-z0-9_]{1,16}``) of the dataset name
		:type dataset_suffix: str | None
		:return: snapshot of the new, running job
		:rtype: Job
		:raises ValueError: malformed session id or dataset suffix, unknown mode,
			page count out of range, or empty key (an empty key would make the scraper fall
			back to the owner's key)
		:raises AlreadyRunning: if this session already has a running job
		:raises ServerBusy: if ``max_workers`` jobs are already running
		"""
		if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
			raise ValueError("Malformed session id")
		if mode not in SCRAPE_MODES:
			raise ValueError(f"Unknown scrape mode: {mode!r}")
		if not isinstance(pages, int) or not 1 <= pages <= MAX_PAGES:
			raise ValueError(f"Pages must be between 1 and {MAX_PAGES}")
		if not api_key or not api_key.strip():
			raise ValueError("A ScrapingBee key is required")
		if dataset_suffix is not None and (
			not isinstance(dataset_suffix, str) or not _DATASET_SUFFIX.fullmatch(dataset_suffix)
		):
			raise ValueError("Malformed dataset suffix")

		slug = slugify(keywords)
		name = slug if dataset_suffix is None else f"{slug}{DATASET_SUFFIX_SEP}{dataset_suffix}"
		session_dir = self._root / session_id
		pages_dir = safe_child(session_dir / "scraped_pages", name)
		db_path = session_dir / "db" / f"{DB_PREFIX}_{name}.sqlite"

		now = self._clock()
		with self._lock:
			self._prune(now)
			running = [j for j in self._jobs.values() if j.state == "running"]
			if any(j.session_id == session_id for j in running):
				raise AlreadyRunning("A search is already running for this visitor")
			if len(running) >= self._max_workers:
				raise ServerBusy("Server busy, try again in a minute")
			job = Job(
				id=secrets.token_hex(8),
				session_id=session_id,
				keywords=keywords,
				slug=slug,
				mode=mode,
				pages=pages,
				db_path=db_path,
				started_at=now,
			)
			self._jobs[job.id] = job
			self._finished[job.id] = threading.Event()
			snapshot = dataclasses.replace(job)
			try:
				self._executor.submit(self._run, job, pages_dir, api_key)
			except RuntimeError:
				self._forget(job.id)
				raise
		logger.info(f"Scrape job {job.id} started ({mode} mode, {pages} page(s))")
		return snapshot

	def _run(self, job: Job, pages_dir: Path, api_key: str) -> None:
		"""Worker: prepare the folders, scrape, ingest each page, record the final state.

		Always ends with a final state and the job's ``finished`` event set,
		whatever happens, so its slot is released.

		:param job: the live job
		:type job: Job
		:param pages_dir: folder for this search's raw pages
		:type pages_dir: Path
		:param api_key: the visitor's ScrapingBee key
		:type api_key: str
		:return: None
		:rtype: None
		"""
		session_dir = self._root / job.session_id
		report_path = session_dir / "data_quality_report.json"
		db_name = str(job.db_path)[: -len(".sqlite")]
		state: JobState = "failed"
		reason: str | None = None

		def on_page(page_number: int, content: str) -> None:
			result = ingest_page(content, page_number, pages_dir, db_name, report_path)
			with self._lock:
				# First page actually delivered, not page 1: a page skipped for
				# an HTTP error never reaches this callback, and every further
				# page costs the visitor credits.
				no_products = job.pages_done == 0 and result.products == 0
				if not no_products:
					job.pages_done = page_number
					job.products += result.products
			if no_products:
				raise _NoProducts

		try:
			if pages_dir.exists():
				shutil.rmtree(pages_dir)
			job.db_path.unlink(missing_ok=True)
			self._scraper(
				save_in=str(pages_dir),
				key_words=job.keywords,
				page_results=job.pages,
				api_key=api_key,
				mode=job.mode,
				on_page=on_page,
			)
			with self._lock:
				state = "done" if job.products > 0 else "no_products"
		except _NoProducts:
			state = "no_products"
		except TargetSiteBlockedError as e:
			state, reason = "blocked", e.mode
		except ScrapingBeeKeyError as e:
			state, reason = "key_error", e.reason
		except Exception as e:
			# No logger.exception: loguru may print local variables, the key among them.
			details = _scrub("".join(traceback.format_exception(e)), api_key)
			logger.error(f"Scrape job {job.id} failed ({type(e).__name__}):\n{details}")
		finally:
			with self._lock:
				job.state = state
				job.error_reason = reason
				job.finished_at = self._clock()
				summary = f"{state}, {job.pages_done} page(s), {job.products} product(s)"
				event = self._finished.get(job.id)
				final = dataclasses.replace(job)
			if self._on_finish is not None:
				try:
					self._on_finish(final)
				except Exception as e:  # noqa: BLE001
					logger.error(f"Scrape job {job.id}: on_finish failed ({type(e).__name__})")
			if event is not None:
				event.set()
		logger.info(f"Scrape job {job.id} ended: {summary}")

	def get(self, session_id: str, job_id: str) -> Job | None:
		"""Snapshot of a job, only for the session that started it.

		:param session_id: visitor's session id
		:type session_id: str
		:param job_id: job id
		:type job_id: str
		:return: the job snapshot, or None if unknown, expired, or another session's
		:rtype: Job | None
		"""
		with self._lock:
			self._prune(self._clock())
			job = self._jobs.get(job_id)
			if job is None or job.session_id != session_id:
				return None
			return dataclasses.replace(job)

	def latest(self, session_id: str) -> Job | None:
		"""Snapshot of the session's most recently started job.

		:param session_id: visitor's session id
		:type session_id: str
		:return: the job snapshot, or None if the session has none
		:rtype: Job | None
		"""
		with self._lock:
			self._prune(self._clock())
			for job in reversed(self._jobs.values()):
				if job.session_id == session_id:
					return dataclasses.replace(job)
		return None

	def wait(self, job_id: str, timeout: float | None = None) -> Job | None:
		"""Block until a job finishes (or the timeout passes) and return its snapshot.

		Meant for tests and shutdown code; pages poll ``get`` instead.

		:param job_id: job id
		:type job_id: str
		:param timeout: maximum seconds to wait, None for no limit
		:type timeout: float | None
		:return: the job snapshot (still ``running`` on timeout), or None if unknown
		:rtype: Job | None
		"""
		with self._lock:
			event = self._finished.get(job_id)
		if event is None:
			return None
		event.wait(timeout)
		with self._lock:
			job = self._jobs.get(job_id)
			return None if job is None else dataclasses.replace(job)

	def shutdown(self, wait: bool = True) -> None:
		"""Stop accepting jobs and, by default, wait for running ones to end.

		:param wait: whether to join the worker threads
		:type wait: bool
		:return: None
		:rtype: None
		"""
		self._executor.shutdown(wait=wait)
