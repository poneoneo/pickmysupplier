import threading

from web.analytics.store import AnalyticsStore


def _rows(store: AnalyticsStore, sql: str, args: tuple = ()) -> list:
	conn = store.connect()
	try:
		return conn.execute(sql, args).fetchall()
	finally:
		conn.close()


def test_start_visit_is_new_once(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")
	assert s.start_visit("v" * 32, "/explore", "linkedin", "desktop") is True
	assert s.start_visit("v" * 32, "/explore", "linkedin", "desktop") is False
	s.close()


def test_creates_parent_directory_lazily(tmp_path):
	path = tmp_path / "nested" / "dir" / "a.sqlite"
	s = AnalyticsStore(path)
	assert not path.parent.exists()
	s.page_view("v" * 32, "/")
	assert path.exists()
	s.close()


def test_page_view_and_visible_time_accumulate(tmp_path):
	t = [100.0]
	s = AnalyticsStore(tmp_path / "a.sqlite", clock=lambda: t[0])
	vid = "v" * 32
	s.start_visit(vid, "/", "direct", "desktop")
	s.page_view(vid, "/explore")
	t[0] = 200.0
	s.visible_time(vid, "/explore", 15000)
	s.visible_time(vid, "/explore", 15000)
	assert _rows(s, "SELECT visible_ms, last_seen FROM visits")[0] == (30000, 200.0)
	assert _rows(s, "SELECT path, visible_ms FROM page_views")[0] == ("/explore", 30000)
	s.close()


def test_feature_step_with_and_without_visit(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")
	s.feature_step("v" * 32, "search", "submit", 120)
	s.feature_step(None, "scrape", "start")
	rows = _rows(s, "SELECT visit_id, feature, step, ms FROM feature_events ORDER BY rowid")
	assert rows == [("v" * 32, "search", "submit", 120), (None, "scrape", "start", None)]
	s.close()


def test_incident_returns_fingerprint(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")
	assert s.incident("search_blocked", "warning", "search", "captcha") == "search_blocked:search"
	row = _rows(s, "SELECT kind, severity, target, message, fingerprint FROM incidents")[0]
	assert row == ("search_blocked", "warning", "search", "captcha", "search_blocked:search")
	s.close()


def test_purge_removes_old_rows(tmp_path):
	t = [1_000_000.0]
	s = AnalyticsStore(tmp_path / "a.sqlite", clock=lambda: t[0])
	s.start_visit("a" * 32, "/", "direct", "mobile")
	s.page_view("a" * 32, "/")
	s.feature_step("a" * 32, "search", "submit")
	s.incident("search_blocked", "warning", "search", "captcha")
	t[0] += 91 * 86400
	assert s.purge() == 4
	for table in ("visits", "page_views", "feature_events", "incidents"):
		assert _rows(s, f"SELECT COUNT(*) FROM {table}")[0][0] == 0
	s.close()


def test_purge_keeps_recent_rows(tmp_path):
	t = [1_000_000.0]
	s = AnalyticsStore(tmp_path / "a.sqlite", clock=lambda: t[0])
	s.start_visit("a" * 32, "/", "direct", "mobile")
	t[0] += 89 * 86400
	assert s.purge() == 0
	s.close()


def test_concurrent_writes(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")

	def work() -> None:
		for i in range(50):
			s.feature_step("v" * 32, "search", f"s{i}")

	threads = [threading.Thread(target=work) for _ in range(8)]
	for th in threads:
		th.start()
	for th in threads:
		th.join()
	assert _rows(s, "SELECT COUNT(*) FROM feature_events")[0][0] == 400
	s.close()


def test_concurrent_first_beacons_only_one_new(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")
	results: list[bool] = []

	def work() -> None:
		results.append(s.start_visit("z" * 32, "/", "direct", "desktop"))

	threads = [threading.Thread(target=work) for _ in range(8)]
	for th in threads:
		th.start()
	for th in threads:
		th.join()
	assert results.count(True) == 1
	s.close()


def test_visits_started_index_exists(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")
	s.start_visit("a" * 32, "/", "direct", "desktop")
	assert _rows(s, "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_visits_started'") == [
		("idx_visits_started",)
	]
	s.close()


def test_visit_exists(tmp_path):
	s = AnalyticsStore(tmp_path / "a.sqlite")
	assert s.visit_exists("a" * 32) is False
	s.start_visit("a" * 32, "/", "direct", "desktop")
	assert s.visit_exists("a" * 32) is True
	assert s.visit_exists("b" * 32) is False
	s.close()
