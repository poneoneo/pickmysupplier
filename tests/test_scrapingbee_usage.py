"""Tests for the ScrapingBee credit-balance reader (no real network)."""

import io
import urllib.error

import pytest
from loguru import logger

from sourcing_intel_cli.proxies_providers import ScrapingBeeKeyError
from sourcing_intel_cli.scrapingbee_usage import CreditBalance, fetch_credit_balance


class _Text:
	"""Collects what loguru writes, as one string."""

	def __init__(self) -> None:
		self.lines: list[str] = []

	@property
	def text(self) -> str:
		return "".join(self.lines)


@pytest.fixture
def caplog_loguru():
	"""Capture loguru output in a list sink, removed on teardown."""
	sink = _Text()
	handler_id = logger.add(sink.lines.append, level="DEBUG")
	yield sink
	logger.remove(handler_id)


class _Response:
	def __init__(self, body: bytes) -> None:
		self._body = body

	def read(self) -> bytes:
		return self._body

	def __enter__(self):
		return self

	def __exit__(self, *exc) -> None:
		return None


def _fake(body: bytes):
	return lambda url, timeout=None: _Response(body)


def _http_error(code: int, body: bytes):
	def opener(url, timeout=None):
		raise urllib.error.HTTPError(url, code, "err", {}, io.BytesIO(body))

	return opener


def _raises(exc: Exception):
	def opener(url, timeout=None):
		raise exc

	return opener


def test_balance_from_usage_json():
	body = b'{"max_api_credit": 1000, "used_api_credit": 410, "max_concurrency": 5}'
	b = fetch_credit_balance("k", opener=_fake(body))
	assert (b.max_credits, b.used_credits, b.remaining) == (1000, 410, 590)


def test_remaining_never_negative():
	assert CreditBalance(max_credits=100, used_credits=150).remaining == 0


def test_401_invalid_key():
	with pytest.raises(ScrapingBeeKeyError) as e:
		fetch_credit_balance("k", opener=_http_error(401, b"Invalid api key"))
	assert e.value.reason == "invalid"


def test_401_quota():
	with pytest.raises(ScrapingBeeKeyError) as e:
		fetch_credit_balance("k", opener=_http_error(401, b"Monthly API calls limit reached: 1000"))
	assert e.value.reason == "quota"


def test_other_http_error_is_unreachable():
	with pytest.raises(RuntimeError, match="Could not reach ScrapingBee") as e:
		fetch_credit_balance("k", opener=_http_error(500, b"boom"))
	assert not isinstance(e.value, ScrapingBeeKeyError)


def test_network_error_is_unreachable():
	with pytest.raises(RuntimeError, match="Could not reach ScrapingBee"):
		fetch_credit_balance("k", opener=_raises(urllib.error.URLError("down")))
	with pytest.raises(RuntimeError, match="Could not reach ScrapingBee"):
		fetch_credit_balance("k", opener=_raises(TimeoutError()))


@pytest.mark.parametrize("body", [b"not json", b"{}", b'{"max_api_credit": 5}', b"[1]"])
def test_malformed_body_is_unreachable(body):
	with pytest.raises(RuntimeError, match="Could not reach ScrapingBee"):
		fetch_credit_balance("k", opener=_fake(body))


def test_key_is_sent_encoded_in_url():
	seen = []

	def opener(url, timeout=None):
		seen.append((url, timeout))
		return _Response(b'{"max_api_credit":1,"used_api_credit":0}')

	fetch_credit_balance("a b&c", opener=opener, timeout=2.0)
	assert seen == [("https://app.scrapingbee.com/api/v1/usage?api_key=a+b%26c", 2.0)]


def test_key_never_logged(caplog_loguru):
	fetch_credit_balance("SECRETKEY123", opener=_fake(b'{"max_api_credit":1,"used_api_credit":0}'))
	for opener in (
		_http_error(401, b"Invalid api key"),
		_raises(urllib.error.URLError("https://x/?api_key=SECRETKEY123")),
		_fake(b"garbage"),
	):
		with pytest.raises(RuntimeError):
			fetch_credit_balance("SECRETKEY123", opener=opener)
	assert "SECRETKEY123" not in caplog_loguru.text


_KEY = "SECRET" + "KEY123"


def _assert_key_free(error: BaseException, key: str) -> None:
	import traceback

	assert key not in str(error)
	assert key not in repr(error)
	assert key not in "".join(traceback.format_exception(error))
	assert error.__context__ is None and error.__cause__ is None


def test_http_client_exception_is_unreachable_and_key_free():
	import http.client

	with pytest.raises(RuntimeError, match="Could not reach ScrapingBee") as e:
		fetch_credit_balance(_KEY, opener=_raises(http.client.IncompleteRead(b"x")))
	_assert_key_free(e.value, _KEY)
	with pytest.raises(RuntimeError, match="Could not reach ScrapingBee"):
		fetch_credit_balance(_KEY, opener=_raises(http.client.BadStatusLine("x")))


def test_failure_reading_401_body_is_unreachable():
	import http.client

	class _BadBody(io.BytesIO):
		def read(self, *args):
			raise http.client.IncompleteRead(b"")

	def opener(url, timeout=None):
		raise urllib.error.HTTPError(url, 401, "err", {}, _BadBody())

	with pytest.raises(RuntimeError, match="Could not reach ScrapingBee") as e:
		fetch_credit_balance(_KEY, opener=opener)
	_assert_key_free(e.value, _KEY)


def test_raised_errors_hold_no_key_context():
	for opener in (
		_http_error(401, b"Invalid api key"),
		_raises(urllib.error.URLError("https://x/?api_key=SECRETKEY123")),
		_fake(b"garbage"),
	):
		with pytest.raises((RuntimeError, ScrapingBeeKeyError)) as e:
			fetch_credit_balance(_KEY, opener=opener)
		_assert_key_free(e.value, _KEY)
