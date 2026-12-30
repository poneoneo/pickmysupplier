"""Tests des notifications ntfy (aucun appel réseau réel)."""

import re
import threading
import time

from web.analytics.notify import Notifier


class Clock:
	def __init__(self) -> None:
		self.now = 1_000_000.0

	def __call__(self) -> float:
		return self.now


class Recorder:
	def __init__(self) -> None:
		self.calls: list[tuple[str, str, dict[str, str]]] = []
		self._lock = threading.Lock()

	def __call__(self, url: str, message: str, headers: dict[str, str]) -> None:
		with self._lock:
			self.calls.append((url, message, headers))


def make(topic: str | None = "secret topic", sender=None):
	clock = Clock()
	rec = Recorder()
	notifier = Notifier("https://ntfy.example", topic, sender=sender or rec, clock=clock)
	return notifier, rec, clock


def test_one_visit_one_message() -> None:
	n, rec, _ = make()
	n.visit("/explore", "desktop", "linkedin")
	n.drain(2)
	assert len(rec.calls) == 1
	url, message, headers = rec.calls[0]
	assert url == "https://ntfy.example/secret%20topic"
	assert message == "Visit · /explore · desktop · from LinkedIn"
	assert headers["Title"] == "PickMySupplier"
	assert headers["Tags"] == "eyes"


def test_direct_label() -> None:
	n, rec, _ = make()
	n.visit("/", "mobile", "direct")
	n.drain(2)
	assert rec.calls[0][1].endswith("from direct")


def test_twelve_visits_then_digest() -> None:
	n, rec, _ = make()
	for _ in range(12):
		n.visit("/", "desktop", "google")
	n.drain(2)
	assert len(rec.calls) == 10
	n.flush_digest()
	n.drain(2)
	assert len(rec.calls) == 11
	assert rec.calls[-1][1] == "2 more visits in the last hour"
	n.flush_digest()
	n.drain(2)
	assert len(rec.calls) == 11


def test_visit_window_slides() -> None:
	n, rec, clock = make()
	for _ in range(10):
		n.visit("/", "desktop", "google")
	clock.now += 3601
	n.visit("/", "desktop", "google")
	n.drain(2)
	assert len(rec.calls) == 11


def test_incident_dedup_and_count() -> None:
	n, rec, clock = make()
	for _ in range(3):
		n.incident("scrape", "error", "/search", "boom")
		clock.now += 200
	n.drain(2)
	assert len(rec.calls) == 1
	assert rec.calls[0][2]["Priority"] == "high"
	assert rec.calls[0][2]["Tags"] == "rotating_light"
	clock.now += 1000
	n.incident("scrape", "error", "/search", "boom")
	n.drain(2)
	assert len(rec.calls) == 2
	assert "×2" in rec.calls[1][1]


def test_warning_headers_and_other_fingerprint() -> None:
	n, rec, _ = make()
	n.incident("slow", "warning", "/a", "m")
	n.incident("slow", "warning", "/b", "m")
	n.drain(2)
	assert len(rec.calls) == 2
	assert rec.calls[0][2]["Priority"] == "default"
	assert rec.calls[0][2]["Tags"] == "warning"


def test_info_ignored_and_no_topic() -> None:
	n, rec, _ = make()
	n.incident("k", "info", "t", "m")
	n.drain(2)
	assert rec.calls == []
	n2, rec2, _ = make(topic=None)
	n2.visit("/", "desktop", "google")
	n2.incident("k", "error", "t", "m")
	n2.flush_digest()
	n2.drain(2)
	assert rec2.calls == []


def test_slow_sender_does_not_block() -> None:
	n, _, _ = make(sender=lambda *_: time.sleep(1))
	start = time.perf_counter()
	n.visit("/", "desktop", "google")
	assert time.perf_counter() - start < 0.2
	n.drain(3)


def test_failing_sender_swallowed() -> None:
	def boom(*_: object) -> None:
		raise RuntimeError("down")

	n, _, _ = make(sender=boom)
	n.visit("/", "desktop", "google")
	n.incident("k", "error", "t", "m")
	n.drain(2)


def test_no_ip_in_messages() -> None:
	n, rec, _ = make()
	n.visit("/", "desktop", "google")
	n.incident("k", "error", "t", "m")
	n.drain(2)
	for _, message, headers in rec.calls:
		assert not re.search(r"\d+\.\d+\.\d+\.\d+", message + " ".join(headers.values()))


def test_from_env(monkeypatch) -> None:
	monkeypatch.setenv("NTFY_TOPIC", "abc")
	monkeypatch.setenv("NTFY_URL", "https://x.example")
	n = Notifier.from_env()
	assert n.enabled
	monkeypatch.delenv("NTFY_TOPIC")
	assert not Notifier.from_env().enabled
