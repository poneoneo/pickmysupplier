import threading

import pytest

from web.rate_limit import SlidingWindowLimiter, acquire_all, client_key


def test_limiter_window():
	t = [0.0]
	lim = SlidingWindowLimiter(2, 10, clock=lambda: t[0])
	assert lim.allow("s") and lim.allow("s") and not lim.allow("s")
	t[0] = 11
	assert lim.allow("s")


def test_keys_are_independent():
	lim = SlidingWindowLimiter(1, 10, clock=lambda: 0.0)
	assert lim.allow("a") and not lim.allow("a")
	assert lim.allow("b")


def test_denied_calls_do_not_extend_the_window():
	t = [0.0]
	lim = SlidingWindowLimiter(1, 10, clock=lambda: t[0])
	assert lim.allow("s")
	t[0] = 9
	assert not lim.allow("s")
	t[0] = 10.5
	assert lim.allow("s")


def test_thread_safe_never_exceeds_limit():
	lim = SlidingWindowLimiter(50, 60)
	results: list[bool] = []

	def worker() -> None:
		for _ in range(20):
			results.append(lim.allow("s"))

	threads = [threading.Thread(target=worker) for _ in range(8)]
	for th in threads:
		th.start()
	for th in threads:
		th.join()
	assert sum(results) == 50


def test_acquire_all_reports_first_full_limiter_and_records_nothing():
	a = SlidingWindowLimiter(5, 10, clock=lambda: 0.0)
	b = SlidingWindowLimiter(1, 10, clock=lambda: 0.0)
	assert acquire_all([(a, "k"), (b, "k")]) is None
	assert acquire_all([(a, "k"), (b, "k")]) == 1
	assert len(a._hits["k"]) == 1


def test_checks_never_create_keys():
	lim = SlidingWindowLimiter(1, 10, clock=lambda: 0.0)
	for i in range(100):
		assert lim.has_room(f"k{i}")
	assert lim._hits == {}
	lim.record("a")
	assert not lim.allow("a")
	assert list(lim._hits) == ["a"]


def test_denied_acquire_does_not_grow_the_dict():
	full = SlidingWindowLimiter(1, 10, clock=lambda: 0.0)
	full.record("ip")
	sessions = SlidingWindowLimiter(5, 10, clock=lambda: 0.0)
	for i in range(100):
		assert acquire_all([(full, "ip"), (sessions, f"s{i}")]) == 0
	assert sessions._hits == {}


def test_expired_key_is_deleted_when_checked():
	t = [0.0]
	lim = SlidingWindowLimiter(1, 10, clock=lambda: t[0])
	lim.record("a")
	t[0] = 11
	assert lim.has_room("a") and "a" not in lim._hits


def test_record_evicts_idle_keys(monkeypatch):
	t = [0.0]
	monkeypatch.setattr(SlidingWindowLimiter, "MAX_KEYS", 5)
	lim = SlidingWindowLimiter(1, 10, clock=lambda: t[0])
	for i in range(5):
		lim.record(f"old{i}")
	t[0] = 20
	lim.record("new")
	assert list(lim._hits) == ["new"]


@pytest.mark.parametrize(
	("host", "key"),
	[
		("203.0.113.7", "203.0.113.7"),
		("::ffff:203.0.113.7", "203.0.113.7"),
		("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "2001:db8:1:2::/64"),
		("2001:db8:1:2::1", "2001:db8:1:2::/64"),
		("fe80::1%eth0", "fe80::/64"),
		("not-an-ip", "unknown"),
		("", "unknown"),
		(None, "unknown"),
	],
)
def test_client_key(host, key):
	assert client_key(host) == key


def test_idle_key_scan_runs_at_most_once_per_second(monkeypatch):
	t = [0.0]
	monkeypatch.setattr(SlidingWindowLimiter, "MAX_KEYS", 5)
	lim = SlidingWindowLimiter(1, 60, clock=lambda: t[0])
	scans: list[float] = []
	real_scan = lim._scan_idle

	def counting_scan(now: float) -> None:
		scans.append(now)
		real_scan(now)

	monkeypatch.setattr(lim, "_scan_idle", counting_scan)
	for i in range(50):
		lim.record(f"live{i}")
	assert len(scans) == 1, "a crowd of live keys is not rescanned on every call"
	t[0] = 1.5
	lim.record("later")
	assert len(scans) == 2
