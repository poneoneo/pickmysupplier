"""In-memory store for visitors' ScrapingBee keys.

A key lives only in this process's memory, keyed by the anonymous session id:
never on disk, never in a log, never sent back to the browser (only a masked
form is ever displayed). It is forgotten after 48 hours without use, the same
delay as ``datasets.cleanup_stale_sessions``.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable

KEY_TTL_SECONDS = 48 * 3600
MAX_ENTRIES = 10_000
_SWEEP_EVERY = 256


def mask_key(key: str) -> str:
	"""Displayable form of a key: four dots and its last 4 characters (dots only if short).

	:param key: the raw key
	:type key: str
	:return: masked text, never the whole key
	:rtype: str
	"""
	return "•••• " + key[-4:] if len(key) > 8 else "••••"


class KeyStore:
	"""Thread-safe, size-bounded, expiring map of session id to ScrapingBee key.

	:param ttl_seconds: idle time after which a key is forgotten
	:type ttl_seconds: float
	:param max_entries: when exceeded, the least recently used keys are evicted
	:type max_entries: int
	:param clock: monotonic-style time source (injectable for tests)
	:type clock: Callable[[], float]
	"""

	def __init__(
		self,
		ttl_seconds: float = KEY_TTL_SECONDS,
		max_entries: int = MAX_ENTRIES,
		clock: Callable[[], float] = time.monotonic,
	) -> None:
		self._ttl = ttl_seconds
		self._max = max_entries
		self._clock = clock
		self._lock = threading.Lock()
		self._entries: OrderedDict[str, tuple[str, float]] = OrderedDict()
		self._writes = 0
		self._refused: set[str] = set()

	def _purge_expired(self, now: float) -> None:
		"""Drop every expired entry (caller holds the lock).

		:param now: current time
		:type now: float
		:return: None
		:rtype: None
		"""
		for sid in [s for s, (_, seen) in self._entries.items() if now - seen > self._ttl]:
			del self._entries[sid]
			self._refused.discard(sid)

	def _live(self, session_id: str, now: float, touch: bool) -> str | None:
		"""Return the live key of a session, lazily dropping it if expired (lock held).

		:param session_id: anonymous session id
		:type session_id: str
		:param now: current time
		:type now: float
		:param touch: whether this access counts as a use
		:type touch: bool
		:return: the key, or None
		:rtype: str | None
		"""
		entry = self._entries.get(session_id)
		if entry is None:
			return None
		key, seen = entry
		if now - seen > self._ttl:
			del self._entries[session_id]
			self._refused.discard(session_id)
			return None
		if touch:
			self._entries[session_id] = (key, now)
			self._entries.move_to_end(session_id)
		return key

	def set(self, session_id: str, raw_key: str) -> str:
		"""Store a session's key after removing whitespace and line breaks.

		:param session_id: anonymous session id
		:type session_id: str
		:param raw_key: key as pasted by the visitor
		:type raw_key: str
		:return: the cleaned key
		:rtype: str
		:raises ValueError: if nothing is left after cleaning
		"""
		key = "".join(raw_key.split())
		if not key:
			raise ValueError("The key is empty")
		now = self._clock()
		with self._lock:
			self._entries[session_id] = (key, now)
			self._refused.discard(session_id)
			self._entries.move_to_end(session_id)
			self._writes += 1
			if self._writes % _SWEEP_EVERY == 0:
				self._purge_expired(now)
			while len(self._entries) > self._max:
				self._refused.discard(self._entries.popitem(last=False)[0])
		return key

	def get(self, session_id: str) -> str | None:
		"""Return the session's key (counts as a use), or None.

		:param session_id: anonymous session id
		:type session_id: str
		:return: the key, or None if unset or expired
		:rtype: str | None
		"""
		with self._lock:
			return self._live(session_id, self._clock(), touch=True)

	def clear(self, session_id: str) -> None:
		"""Forget the session's key.

		:param session_id: anonymous session id
		:type session_id: str
		:return: None
		:rtype: None
		"""
		with self._lock:
			self._entries.pop(session_id, None)
			self._refused.discard(session_id)

	def mark_refused(self, session_id: str, key: str) -> bool:
		"""Remember that the session's current key was refused, and say whether this is news.

		The flag is reset when a new key is stored, so each refused key is reported once.

		:param session_id: anonymous session id
		:type session_id: str
		:param key: the key that was refused (ignored if it is no longer the stored one)
		:type key: str
		:return: True the first time this stored key is marked, else False
		:rtype: bool
		"""
		with self._lock:
			if self._live(session_id, self._clock(), touch=False) != key or session_id in self._refused:
				return False
			self._refused.add(session_id)
			return True

	def masked(self, session_id: str) -> str | None:
		"""Return the displayable form of the key: four dots and its last 4 characters.

		:param session_id: anonymous session id
		:type session_id: str
		:return: e.g. ``"•••• XYZ9"`` (only ``"••••"`` for a key of 8 characters or fewer), or None if no key
		:rtype: str | None
		"""
		with self._lock:
			key = self._live(session_id, self._clock(), touch=False)
		return None if key is None else mask_key(key)


key_store = KeyStore()
