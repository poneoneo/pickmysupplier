import threading

from web.rate_limit import SlidingWindowLimiter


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
