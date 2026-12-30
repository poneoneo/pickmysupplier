import threading
from pathlib import Path

import pytest
from loguru import logger

from sourcing_intel_cli.explore_data import load_products_with_suppliers
from sourcing_intel_cli.proxies_providers import (
	SCRAPE_MODES,
	ScrapingBeeKeyError,
	TargetSiteBlockedError,
)
from web.jobs import AlreadyRunning, Job, JobManager, ServerBusy

FIXTURE = Path(__file__).parent.parent / "fixtures" / "scraped_pages_cards" / "page_1.html"
EMPTY_PAGE = "<html><body><p>No results</p></body></html>"
S1 = "a1b2c3d4e5f6"
S2 = "0123456789ab"
KEY = "SECRETKEY1234567890"


def _page(n: int) -> str:
	"""Fixture page whose 3 product titles are made distinct for page `n` (> 1)."""
	html = FIXTURE.read_text(encoding="utf-8")
	return html if n == 1 else html.replace("</span></a></h2>", f" v{n}</span></a></h2>")


def _fake_scraper(pages: int, block_at: int | None = None, raise_exc: Exception | None = None, calls: list | None = None):
	"""Scraper stand-in: hands `pages` fixture pages to `on_page`, optionally blocked or failing."""

	def scraper(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		if calls is not None:
			calls.append(
				{"save_in": save_in, "key_words": key_words, "page_results": page_results, "api_key": api_key, "mode": mode}
			)
		for n in range(1, pages + 1):
			if block_at == n:
				raise TargetSiteBlockedError("captcha", mode=mode)
			on_page(n, _page(n))
		if raise_exc is not None:
			raise raise_exc

	return scraper


def _empty_scraper(pages_requested: list):
	"""Scraper stand-in whose pages carry no product; records each page handed over."""

	def scraper(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		for n in range(1, page_results + 1):
			pages_requested.append(n)
			on_page(n, EMPTY_PAGE)

	return scraper


@pytest.fixture
def release():
	"""Event that `_slow_scraper` blocks on, released at teardown so no thread lingers."""
	event = threading.Event()
	yield event
	event.set()


def _slow_scraper(release: threading.Event):
	"""Scraper stand-in that blocks until `release` is set, then returns one page."""

	def scraper(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		release.wait(10)
		on_page(1, _page(1))

	return scraper


@pytest.fixture
def managers(release):
	"""Factory of JobManagers that are all shut down (threads joined) at teardown."""
	made: list[JobManager] = []

	def make(**kwargs) -> JobManager:
		jm = JobManager(**kwargs)
		made.append(jm)
		return jm

	yield make
	release.set()
	for jm in made:
		jm.shutdown()
	assert not [t for t in threading.enumerate() if t.name.startswith("scrape-job")]


def _run(jm: JobManager, job: Job) -> Job:
	"""Wait (10 s max) for a job to finish and return its final snapshot."""
	final = jm.wait(job.id, timeout=10)
	assert final is not None and final.state != "running", "job did not finish within 10 s"
	return final


def test_blocked_on_page_2_keeps_page_1(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=2, block_at=2), sessions_root=tmp_path)
	job = _run(jm, jm.start(S1, "wireless earbuds", "html", 2, KEY))
	assert job.state == "blocked" and job.error_reason == "html" and job.pages_done == 1
	assert job.products == 3
	assert len(load_products_with_suppliers(job.db_path)) == 3


def test_two_pages_done(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=2), sessions_root=tmp_path)
	job = _run(jm, jm.start(S1, "wireless earbuds", "api", 2, KEY))
	assert job.state == "done" and job.pages_done == 2 and job.products == 6
	assert job.error_reason is None and job.finished_at is not None and job.seconds_left is None
	assert len(load_products_with_suppliers(job.db_path)) == 6
	assert job.db_path == tmp_path / S1 / "db" / "sourcing_intel_wireless_earbuds.sqlite"
	assert (tmp_path / S1 / "scraped_pages" / "wireless_earbuds" / "page_2").is_dir()
	assert (tmp_path / S1 / "data_quality_report.json").is_file()


def test_scraper_receives_the_request_and_key(managers, tmp_path):
	calls: list = []
	jm = managers(scraper=_fake_scraper(pages=1, calls=calls), sessions_root=tmp_path)
	_run(jm, jm.start(S1, "wireless earbuds", "html", 3, KEY))
	(call,) = calls
	assert call["key_words"] == "wireless earbuds" and call["page_results"] == 3
	assert call["mode"] == "html" and call["api_key"] == KEY
	assert Path(call["save_in"]) == (tmp_path / S1 / "scraped_pages" / "wireless_earbuds").resolve()


def test_key_is_never_kept_on_the_job(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	job = jm.start(S1, "earbuds", "html", 1, KEY)
	final = _run(jm, job)
	for snapshot in (job, final, jm.get(S1, job.id), jm.latest(S1)):
		assert KEY not in repr(snapshot)
		assert KEY not in repr(vars(snapshot))


def test_one_running_job_per_session(managers, release, tmp_path):
	jm = managers(scraper=_slow_scraper(release), sessions_root=tmp_path)
	first = jm.start(S1, "a", "html", 1, KEY)
	with pytest.raises(AlreadyRunning):
		jm.start(S1, "b", "html", 1, KEY)
	release.set()
	assert _run(jm, first).state == "done"
	assert jm.start(S1, "b", "html", 1, KEY).state == "running"


def test_server_busy_over_limit(managers, release, tmp_path):
	jm = managers(max_workers=1, scraper=_slow_scraper(release), sessions_root=tmp_path)
	first = jm.start(S1, "a", "html", 1, KEY)
	with pytest.raises(ServerBusy):
		jm.start(S2, "b", "html", 1, KEY)
	release.set()
	_run(jm, first)
	assert jm.start(S2, "b", "html", 1, KEY).state == "running"


def test_seconds_left_while_running(managers, release, tmp_path):
	jm = managers(scraper=_slow_scraper(release), sessions_root=tmp_path)
	job = jm.start(S1, "a", "html", 4, KEY)
	running = jm.get(S1, job.id)
	assert running.state == "running" and running.pages_done == 0
	assert running.seconds_left == 4 * SCRAPE_MODES["html"].seconds_per_page


def test_job_of_other_session_is_invisible(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	job = jm.start(S1, "a", "html", 1, KEY)
	assert jm.get(S2, job.id) is None
	assert jm.get(S1, "nope") is None
	assert jm.latest(S2) is None
	_run(jm, job)
	assert jm.get(S1, job.id).id == job.id


def test_latest_is_the_most_recent_job(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	_run(jm, jm.start(S1, "a", "html", 1, KEY))
	second = _run(jm, jm.start(S1, "b", "html", 1, KEY))
	assert jm.latest(S1).id == second.id and jm.latest(S1).keywords == "b"


@pytest.mark.parametrize("kw", ["!!!", "x" * 500, "../../etc"])
def test_odd_keywords_stay_inside_session_folder(managers, tmp_path, kw):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	job = _run(jm, jm.start(S1, kw, "html", 1, KEY))
	assert job.state == "done"
	assert job.db_path.resolve().is_relative_to((tmp_path / S1).resolve())
	assert sorted(p.name for p in tmp_path.iterdir()) == [S1]


@pytest.mark.parametrize("sid", ["s1", "../../etc", "A1B2C3D4E5F6", "a1b2c3d4e5f6/", ""])
def test_malformed_session_id_refused(managers, tmp_path, sid):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	with pytest.raises(ValueError):
		jm.start(sid, "a", "html", 1, KEY)
	assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
	("mode", "pages", "key"),
	[("nope", 1, KEY), ("html", 0, KEY), ("html", 51, KEY), ("html", 1, ""), ("html", 1, "   ")],
)
def test_bad_request_refused(managers, tmp_path, mode, pages, key):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	with pytest.raises(ValueError):
		jm.start(S1, "a", mode, pages, key)
	assert jm.latest(S1) is None


def _sequence(*runs):
	"""Scraper stand-in that runs the next of `runs` (scrapers) on each call."""
	queue = list(runs)

	def scraper(**kwargs):
		return queue.pop(0)(**kwargs)

	return scraper


def _pages_scraper(*numbers: int):
	"""Scraper stand-in delivering `_page(n)` for each given n, as pages 1, 2, …"""

	def scraper(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		for position, n in enumerate(numbers, start=1):
			on_page(position, _page(n))

	return scraper


def _names(db_path: Path) -> list[str]:
	return sorted(load_products_with_suppliers(db_path)["product_name"])


def _session_files(tmp_path: Path) -> list[str]:
	"""Every file and folder name under the session's db and scraped_pages folders."""
	session = tmp_path / S1
	return sorted(p.name for folder in ("db", "scraped_pages") if (session / folder).is_dir() for p in (session / folder).iterdir())


def _blocked_on_page_1(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
	raise TargetSiteBlockedError("captcha", mode=mode)


def _key_error_first(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
	raise ScrapingBeeKeyError("out of credits", reason="quota")


def test_same_keywords_start_fresh(managers, tmp_path):
	"""A successful re-run replaces the previous offers and raw pages."""
	jm = managers(scraper=_sequence(_pages_scraper(2), _pages_scraper(1)), sessions_root=tmp_path)
	first = _run(jm, jm.start(S1, "earbuds", "html", 1, KEY))
	old_names = _names(first.db_path)
	stale = tmp_path / S1 / "scraped_pages" / "earbuds" / "page_9"
	stale.mkdir()
	job = _run(jm, jm.start(S1, "earbuds", "html", 1, KEY))
	assert job.state == "done" and job.db_path == first.db_path
	new_names = _names(job.db_path)
	assert len(new_names) == 3 and not set(new_names) & set(old_names)
	assert not stale.exists()
	assert _session_files(tmp_path) == ["earbuds", "sourcing_intel_earbuds.sqlite"]


@pytest.mark.parametrize(
	"second_run",
	[_blocked_on_page_1, _key_error_first, _empty_scraper([]), _fake_scraper(pages=0, raise_exc=RuntimeError("x"))],
	ids=["blocked", "key_error", "no_products", "failed"],
)
def test_rerun_without_any_product_keeps_the_previous_dataset(managers, tmp_path, second_run):
	jm = managers(scraper=_sequence(_pages_scraper(1), second_run), sessions_root=tmp_path)
	first = _run(jm, jm.start(S1, "earbuds", "html", 1, KEY))
	before = _names(first.db_path)
	job = _run(jm, jm.start(S1, "earbuds", "html", 2, KEY))
	assert job.state != "done" and job.pages_done == 0 and job.db_path == first.db_path
	assert _names(job.db_path) == before and len(before) == 3
	assert (tmp_path / S1 / "scraped_pages" / "earbuds" / "page_1").is_dir()
	# No staging leftovers, and only the real dataset is ever listed.
	assert _session_files(tmp_path) == ["earbuds", "sourcing_intel_earbuds.sqlite"]


def test_blocked_on_page_1_keeps_the_previous_dataset(managers, tmp_path):
	jm = managers(scraper=_sequence(_pages_scraper(1), _blocked_on_page_1), sessions_root=tmp_path)
	first = _run(jm, jm.start(S1, "earbuds", "html", 1, KEY))
	job = _run(jm, jm.start(S1, "earbuds", "api", 1, KEY))
	assert job.state == "blocked" and job.error_reason == "api"
	assert len(load_products_with_suppliers(first.db_path)) == 3


def test_key_error_keeps_the_previous_dataset(managers, tmp_path):
	jm = managers(scraper=_sequence(_pages_scraper(1), _key_error_first), sessions_root=tmp_path)
	first = _run(jm, jm.start(S1, "earbuds", "html", 1, KEY))
	job = _run(jm, jm.start(S1, "earbuds", "html", 1, KEY))
	assert job.state == "key_error" and job.error_reason == "quota"
	assert len(load_products_with_suppliers(first.db_path)) == 3


def test_progressive_rows_visible_during_a_rerun(managers, release, tmp_path):
	"""Before its first product the re-run leaves the old offers readable; after it, its own rows show at once."""
	page_1_stored = threading.Event()
	may_start = threading.Event()

	def slow_rerun(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		may_start.wait(10)
		on_page(1, _page(1))
		page_1_stored.set()
		release.wait(10)
		on_page(2, _page(3))

	jm = managers(scraper=_sequence(_pages_scraper(2), slow_rerun), sessions_root=tmp_path)
	from sourcing_intel_cli.datasets import discover_databases

	first = _run(jm, jm.start(S1, "earbuds", "html", 1, KEY))
	old_names = _names(first.db_path)
	job = jm.start(S1, "earbuds", "html", 2, KEY)
	assert _names(job.db_path) == old_names
	may_start.set()
	assert page_1_stored.wait(10)
	running = jm.get(S1, job.id)
	assert running.state == "running" and running.pages_done == 1 and running.products == 3
	page_1_names = _names(running.db_path)
	assert len(page_1_names) == 3 and not set(page_1_names) & set(old_names)
	assert discover_databases(first.db_path.parent) == [first.db_path]
	release.set()
	final = _run(jm, job)
	assert final.state == "done" and len(_names(final.db_path)) == 6


def test_page_without_products_stops_with_no_products(managers, tmp_path):
	requested: list = []
	jm = managers(scraper=_empty_scraper(requested), sessions_root=tmp_path)
	job = _run(jm, jm.start(S1, "nothing", "html", 3, KEY))
	assert job.state == "no_products" and job.pages_done == 0 and job.products == 0
	assert requested == [1]


def test_first_delivered_page_empty_stops_even_after_a_skipped_page_1(managers, tmp_path):
	"""Page 1 failed at HTTP level (skipped, no callback): an empty page 2 must still stop the scrape."""
	requested: list = []

	def scraper(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		for n in range(2, page_results + 1):
			requested.append(n)
			on_page(n, EMPTY_PAGE)

	jm = managers(scraper=scraper, sessions_root=tmp_path)
	job = _run(jm, jm.start(S1, "nothing", "html", 5, KEY))
	assert job.state == "no_products" and job.pages_done == 0 and job.products == 0
	assert requested == [2]


def test_later_empty_page_does_not_stop_the_scrape(managers, tmp_path):
	def scraper(*, save_in, key_words, page_results, api_key=None, mode="api", on_page=None):
		on_page(1, _page(1))
		on_page(2, EMPTY_PAGE)
		on_page(3, _page(3))

	jm = managers(scraper=scraper, sessions_root=tmp_path)
	job = _run(jm, jm.start(S1, "earbuds", "html", 3, KEY))
	assert job.state == "done" and job.pages_done == 3 and job.products == 6


def test_request_timeout_ends_failed_and_frees_the_slot(managers, tmp_path):
	from sourcing_intel_cli.proxies_providers import ScrapeRequestError

	jm = managers(
		max_workers=1,
		scraper=_fake_scraper(pages=1, raise_exc=ScrapeRequestError("TimeoutError", timed_out=True)),
		sessions_root=tmp_path,
	)
	job = _run(jm, jm.start(S1, "earbuds", "html", 2, KEY))
	assert job.state == "failed" and job.pages_done == 1
	assert len(load_products_with_suppliers(job.db_path)) == 3
	assert jm.start(S2, "other", "html", 1, KEY).state == "running"


def test_scrape_with_no_page_at_all_is_no_products(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=0), sessions_root=tmp_path)
	job = _run(jm, jm.start(S1, "nothing", "html", 2, KEY))
	assert job.state == "no_products" and job.pages_done == 0


def test_key_error_state(managers, tmp_path):
	jm = managers(
		scraper=_fake_scraper(pages=1, raise_exc=ScrapingBeeKeyError("out of credits", reason="quota")),
		sessions_root=tmp_path,
	)
	job = _run(jm, jm.start(S1, "earbuds", "api", 2, KEY))
	assert job.state == "key_error" and job.error_reason == "quota" and job.pages_done == 1
	assert len(load_products_with_suppliers(job.db_path)) == 3


def test_unexpected_error_is_failed_and_logged_without_the_key(managers, tmp_path):
	messages: list[str] = []
	sink = logger.add(lambda m: messages.append(str(m)), level="DEBUG")
	try:
		boom = RuntimeError(f"GET https://app.scrapingbee.com/api/v1/?api_key={KEY}&url=x failed")
		jm = managers(scraper=_fake_scraper(pages=1, raise_exc=boom), sessions_root=tmp_path)
		job = _run(jm, jm.start(S1, "earbuds", "api", 2, KEY))
	finally:
		logger.remove(sink)
	assert job.state == "failed" and job.pages_done == 1
	assert any(job.id in m and "RuntimeError" in m for m in messages)
	assert not any(KEY in m for m in messages)
	assert len(load_products_with_suppliers(job.db_path)) == 3


def test_failed_job_releases_its_slot(managers, tmp_path):
	jm = managers(max_workers=1, scraper=_fake_scraper(pages=1, raise_exc=ValueError("x")), sessions_root=tmp_path)
	assert _run(jm, jm.start(S1, "a", "html", 1, KEY)).state == "failed"
	assert _run(jm, jm.start(S1, "b", "html", 1, KEY)).state == "failed"


def test_finished_jobs_expire_after_48h(managers, tmp_path):
	now = [1000.0]
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path, clock=lambda: now[0])
	old = _run(jm, jm.start(S1, "a", "html", 1, KEY))
	now[0] += 47 * 3600
	assert jm.get(S1, old.id) is not None
	now[0] += 2 * 3600
	_run(jm, jm.start(S2, "b", "html", 1, KEY))
	assert jm.get(S1, old.id) is None and jm.latest(S1) is None


def test_registry_is_bounded(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=0), sessions_root=tmp_path, max_entries=2)
	jobs = [_run(jm, jm.start(S1, f"k{i}", "html", 1, KEY)) for i in range(4)]
	assert jm.get(S1, jobs[0].id) is None and jm.get(S1, jobs[1].id) is None
	assert jm.get(S1, jobs[3].id) is not None and jm.latest(S1).id == jobs[3].id


def test_wait_on_unknown_job_returns_none(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	assert jm.wait("missing", timeout=0.01) is None


def test_dataset_suffix_gets_its_own_database_and_folder(managers, tmp_path):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	first = _run(jm, jm.start(S1, "wireless earbuds", "html", 1, KEY))
	second = _run(jm, jm.start(S1, "wireless earbuds", "api", 1, KEY, dataset_suffix="search_api"))
	assert second.db_path == tmp_path / S1 / "db" / "sourcing_intel_wireless_earbuds.search_api.sqlite"
	assert (tmp_path / S1 / "scraped_pages" / "wireless_earbuds.search_api" / "page_1").is_dir()
	assert len(load_products_with_suppliers(first.db_path)) == 3
	assert len(load_products_with_suppliers(second.db_path)) == 3


@pytest.mark.parametrize("suffix", ["", "Search", "../x", "a.b", "x" * 17, 3])
def test_malformed_dataset_suffix_refused(managers, tmp_path, suffix):
	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path)
	with pytest.raises(ValueError):
		jm.start(S1, "earbuds", "html", 1, KEY, dataset_suffix=suffix)


def test_on_finish_gets_the_final_snapshot_before_wait_returns(managers, tmp_path):
	seen: list[Job] = []
	jm = managers(scraper=_fake_scraper(pages=2, block_at=2), sessions_root=tmp_path, on_finish=seen.append)
	job = _run(jm, jm.start(S1, "earbuds", "api", 2, KEY))
	assert [(j.id, j.state, j.error_reason, j.pages_done) for j in seen] == [(job.id, "blocked", "api", 1)]


def test_on_finish_runs_before_the_final_state_is_published(managers, tmp_path):
	"""A poll during on_finish still sees `running`, so it can never offer a retry on a mode not yet recorded as failed."""
	states_seen: list[str] = []
	holder: dict = {}

	def on_finish(final: Job) -> None:
		states_seen.append(final.state)
		states_seen.append(holder["jm"].get(final.session_id, final.id).state)

	jm = managers(scraper=_fake_scraper(pages=2, block_at=2), sessions_root=tmp_path, on_finish=on_finish)
	holder["jm"] = jm
	job = _run(jm, jm.start(S1, "earbuds", "api", 2, KEY))
	assert states_seen == ["blocked", "running"]
	assert job.state == "blocked" and jm.get(S1, job.id).state == "blocked"


def test_on_finish_error_is_swallowed(managers, tmp_path):
	def boom(job):
		raise RuntimeError("callback failed")

	jm = managers(scraper=_fake_scraper(pages=1), sessions_root=tmp_path, on_finish=boom)
	assert _run(jm, jm.start(S1, "earbuds", "api", 1, KEY)).state == "done"
	assert _run(jm, jm.start(S1, "other", "api", 1, KEY)).state == "done"


def test_running_session_ids_lists_only_running_jobs(managers, release, tmp_path):
	jm = managers(scraper=_slow_scraper(release), sessions_root=tmp_path)
	job = jm.start(S1, "wireless earbuds", "api", 1, KEY)
	assert jm.running_session_ids() == {S1}
	release.set()
	_run(jm, job)
	assert jm.running_session_ids() == set()
