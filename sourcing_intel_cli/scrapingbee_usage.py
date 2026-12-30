"""Read a ScrapingBee key's remaining credits from its free usage endpoint.

The call costs no credit. The request URL carries the API key, so it is
never logged and never kept in an exception chain.
"""

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from .proxies_providers import _QUOTA_REACHED, ScrapingBeeKeyError

USAGE_ENDPOINT = "https://app.scrapingbee.com/api/v1/usage"

_UNREACHABLE = "Could not reach ScrapingBee"


@dataclass(frozen=True)
class CreditBalance:
	"""A ScrapingBee key's monthly credit allowance and consumption.

	:param max_credits: Credits included in the plan for the period.
	:type max_credits: int
	:param used_credits: Credits already spent this period.
	:type used_credits: int
	"""

	max_credits: int
	used_credits: int

	@property
	def remaining(self) -> int:
		"""Credits left, never below zero.

		:return: ``max_credits - used_credits``, floored at 0.
		:rtype: int
		"""
		return max(self.max_credits - self.used_credits, 0)


def fetch_credit_balance(
	api_key: str,
	*,
	opener: Callable[..., Any] = urllib.request.urlopen,
	timeout: float = 5.0,
) -> CreditBalance:
	"""Ask ScrapingBee how many credits `api_key` has left (free call).

	:param api_key: The visitor's ScrapingBee key.
	:type api_key: str
	:param opener: Callable like ``urllib.request.urlopen`` (injectable for tests).
	:type opener: Callable[..., Any]
	:param timeout: Network timeout in seconds.
	:type timeout: float
	:return: The key's credit balance.
	:rtype: CreditBalance
	:raises ScrapingBeeKeyError: On HTTP 401 (`reason` is ``"quota"`` or ``"invalid"``).
	:raises RuntimeError: If ScrapingBee can't be reached or answers unusably.
	"""
	url = f"{USAGE_ENDPOINT}?{urlencode({'api_key': api_key})}"
	# Failures are recorded inside the handlers and raised after them, so the
	# raised error has no __context__ pointing at an exception that carries the URL.
	key_problem: str | None = None
	try:
		with opener(url, timeout=timeout) as response:
			payload = json.loads(response.read())
		return CreditBalance(
			max_credits=int(payload["max_api_credit"]),
			used_credits=int(payload["used_api_credit"]),
		)
	except urllib.error.HTTPError as http_error:
		try:
			if http_error.code == 401:
				body = http_error.read().decode("utf-8", errors="replace")
				key_problem = "quota" if _QUOTA_REACHED.search(body) else "invalid"
		except (OSError, ValueError, http.client.HTTPException):
			key_problem = None
	except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
		key_problem = None
	if key_problem == "quota":
		raise ScrapingBeeKeyError("The ScrapingBee key has run out of credits.", reason="quota")
	if key_problem == "invalid":
		raise ScrapingBeeKeyError("The ScrapingBee key is invalid, expired, or revoked.", reason="invalid")
	raise RuntimeError(_UNREACHABLE)
