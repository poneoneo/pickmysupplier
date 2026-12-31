"""In-memory sliding-window rate limiter."""

import ipaddress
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
		self._last_scan = float("-inf")

	MAX_KEYS = 10_000
	# A full scan costs O(keys): with many live keys it must not run on every call.
	SCAN_INTERVAL_SECONDS = 1.0

	def _live_hits(self, key: str, now: float) -> deque[float] | None:
		"""Hits of ``key`` still inside the window, without creating the key (caller holds the lock).

		A key whose hits have all expired is deleted.

		:param key: who is calling
		:type key: str
		:param now: current time
		:type now: float
		:return: the remaining hits, or ``None`` if there are none
		:rtype: deque[float] | None
		"""
		hits = self._hits.get(key)
		if hits is None:
			return None
		while hits and now - hits[0] >= self.window_seconds:
			hits.popleft()
		if not hits:
			del self._hits[key]
			return None
		return hits

	def _evict_idle(self, now: float) -> None:
		"""Forget idle keys once there are too many, scanning at most once per ``SCAN_INTERVAL_SECONDS``.

		Caller holds the lock.

		:param now: current time
		:type now: float
		:return: None
		:rtype: None
		"""
		if len(self._hits) > self.MAX_KEYS and now - self._last_scan >= self.SCAN_INTERVAL_SECONDS:
			self._last_scan = now
			self._scan_idle(now)

	def _scan_idle(self, now: float) -> None:
		"""Delete every key with no hit left in the window (caller holds the lock).

		:param now: current time
		:type now: float
		:return: None
		:rtype: None
		"""
		for k in [k for k, h in self._hits.items() if not h or now - h[-1] >= self.window_seconds]:
			del self._hits[k]

	def has_room(self, key: str) -> bool:
		"""Whether ``key`` could make a call now, without recording one or creating the key.

		:param key: who is calling
		:type key: str
		:return: whether the call would be allowed
		:rtype: bool
		"""
		with self._lock:
			hits = self._live_hits(key, self._clock())
			return hits is None or len(hits) < self.limit

	def record(self, key: str) -> None:
		"""Record a call for ``key`` unconditionally.

		:param key: who is calling
		:type key: str
		:return: None
		:rtype: None
		"""
		with self._lock:
			now = self._clock()
			hits = self._live_hits(key, now)
			if hits is None:
				hits = self._hits[key] = deque()
			hits.append(now)
			self._evict_idle(now)

	def allow(self, key: str) -> bool:
		"""Record a call for ``key`` if it is within the limit.

		:param key: who is calling (a session id)
		:type key: str
		:return: whether the call is allowed
		:rtype: bool
		"""
		with self._lock:
			now = self._clock()
			hits = self._live_hits(key, now)
			if hits is not None and len(hits) >= self.limit:
				return False
			if hits is None:
				hits = self._hits[key] = deque()
			hits.append(now)
			self._evict_idle(now)
			return True


def client_key(host: str | None) -> str:
	"""Rate-limit key of a client address: IPv4-mapped IPv6 becomes the IPv4, other IPv6 its /64.

	One client owns a whole /64, so rotating inside it must not grant a fresh quota.

	:param host: ``request.client.host``
	:type host: str | None
	:return: normalised key, ``"unknown"`` if absent or not an IP
	:rtype: str
	"""
	try:
		address = ipaddress.ip_address((host or "").split("%")[0])
	except ValueError:
		return "unknown"
	if isinstance(address, ipaddress.IPv6Address):
		if address.ipv4_mapped is not None:
			return str(address.ipv4_mapped)
		return str(ipaddress.ip_network(f"{address}/64", strict=False))
	return str(address)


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
