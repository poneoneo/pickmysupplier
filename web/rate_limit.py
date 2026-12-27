"""In-memory sliding-window rate limiter."""

import threading
import time
from collections import deque
from collections.abc import Callable


class SlidingWindowLimiter:
	"""Allow at most ``limit`` calls per ``window_seconds`` for each key. Thread-safe.

	Denied calls are not recorded, so they never extend the window.

	:param limit: calls allowed per window
	:type limit: int
	:param window_seconds: window length in seconds
	:type window_seconds: float
	:param clock: monotonic time source (injectable for tests)
	:type clock: Callable[[], float]
	"""

	def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
		self.limit = limit
		self.window_seconds = window_seconds
		self._clock = clock
		self._hits: dict[str, deque[float]] = {}
		self._lock = threading.Lock()

	def _prune(self, key: str, now: float) -> deque[float]:
		"""Drop the hits of ``key`` that left the window (caller holds the lock).

		:param key: who is calling
		:type key: str
		:param now: current time
		:type now: float
		:return: the remaining hits
		:rtype: deque[float]
		"""
		hits = self._hits.setdefault(key, deque())
		while hits and now - hits[0] >= self.window_seconds:
			hits.popleft()
		return hits

	def has_room(self, key: str) -> bool:
		"""Whether ``key`` could make a call now, without recording one.

		:param key: who is calling
		:type key: str
		:return: whether the call would be allowed
		:rtype: bool
		"""
		with self._lock:
			return len(self._prune(key, self._clock())) < self.limit

	def record(self, key: str) -> None:
		"""Record a call for ``key`` unconditionally.

		:param key: who is calling
		:type key: str
		:return: None
		:rtype: None
		"""
		with self._lock:
			now = self._clock()
			self._prune(key, now).append(now)

	def allow(self, key: str) -> bool:
		"""Record a call for ``key`` if it is within the limit.

		:param key: who is calling (a session id)
		:type key: str
		:return: whether the call is allowed
		:rtype: bool
		"""
		now = self._clock()
		with self._lock:
			hits = self._hits.setdefault(key, deque())
			while hits and now - hits[0] >= self.window_seconds:
				hits.popleft()
			if len(hits) >= self.limit:
				return False
			hits.append(now)
			# Forget idle keys so the dict cannot grow without bound.
			if len(self._hits) > 10_000:
				for k in [k for k, h in self._hits.items() if not h or now - h[-1] >= self.window_seconds]:
					del self._hits[k]
			return True


_ACQUIRE_LOCK = threading.Lock()


def acquire_all(checks: list[tuple[SlidingWindowLimiter, str]]) -> int | None:
	"""Record one call on every limiter, or on none if any of them is full.

	:param checks: ``(limiter, key)`` pairs, in the order they are reported
	:type checks: list[tuple[SlidingWindowLimiter, str]]
	:return: index of the first full limiter (nothing recorded), or ``None`` if all accepted
	:rtype: int | None
	"""
	with _ACQUIRE_LOCK:
		for index, (limiter, key) in enumerate(checks):
			if not limiter.has_room(key):
				return index
		for limiter, key in checks:
			limiter.record(key)
	return None
