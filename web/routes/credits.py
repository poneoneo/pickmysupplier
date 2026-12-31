"""The nav's credits-used pill (with its gauge) and the ScrapingBee key form.

The key goes from the form into server memory (``web.keys``) and is never
rendered, logged or put in a URL; only its masked form is shown.
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from loguru import logger

from sourcing_intel_cli.proxies_providers import ScrapingBeeKeyError
from sourcing_intel_cli.scrapingbee_usage import fetch_credit_balance
from web.analytics.service import get_analytics, visit_id_of
from web.keys import key_store, mask_key
from web.rate_limit import SlidingWindowLimiter, client_key
from web.rendering import render
from web.sessions import require_csrf, session_id

router = APIRouter()

# Elements the key form can be opened in: the nav's slot (default) and the Search page's.
KEY_FORM_SLOTS = ("key-form-slot", "search-key-slot")

# Each pill refresh is a ScrapingBee call: cap them per client network.
credits_limiter = SlidingWindowLimiter(limit=120, window_seconds=3600)

QUOTA_MESSAGE = (
	"Your ScrapingBee key has no credits left. Check your ScrapingBee dashboard, free credits are limited."
)
INVALID_MESSAGE = (
	"Your ScrapingBee key was refused (invalid, expired, or revoked). "
	"Copy it again from your ScrapingBee dashboard."
)


def balance_state(request: Request, key: str) -> dict[str, object]:
	"""Ask ScrapingBee for a key's balance, through the per-client limiter.

	Shared by the pill and the Search page's estimate, so both count against
	the same limit and report the same errors.

	:param request: current request (its client address is the limiter key)
	:type request: Request
	:param key: the visitor's ScrapingBee key
	:type key: str
	:return: ``state`` (``ok``, ``refused`` or ``unavailable``), with
		``used`` / ``maximum`` (credits consumed this period, as the ScrapingBee
		dashboard shows them) when ``ok`` and ``reason`` when ``refused``
	:rtype: dict[str, object]
	"""
	if not credits_limiter.allow(client_key(request.client.host if request.client else None)):
		get_analytics().incident("rate_limited", "info", request.url.path, "Credits limit reached")
		return {"state": "unavailable"}
	try:
		balance = fetch_credit_balance(key)
	except ScrapingBeeKeyError as error:
		if key_store.mark_refused(session_id(request), key):
			get_analytics().server_step(visit_id_of(request), "key", "refused")
			get_analytics().incident("key_refused", "warning", "credits", f"ScrapingBee key refused ({error.reason})")
		return {"state": "refused", "reason": QUOTA_MESSAGE if error.reason == "quota" else INVALID_MESSAGE}
	except RuntimeError:
		logger.warning("ScrapingBee credit balance unavailable")
		return {"state": "unavailable"}
	return {"state": "ok", "used": balance.used_credits, "maximum": balance.max_credits}


def credit_gauge(used: int, maximum: int) -> dict[str, object]:
	"""Fill width and colour level of the pill's "credits used" gauge.

	Computed here from ScrapingBee's integers, never from user input, so the
	width can go into an inline style.

	:param used: credits consumed this period
	:type used: int
	:param maximum: the period's allowance
	:type maximum: int
	:return: ``width`` (whole percent, clamped to 0-100) and ``level``
		(``ok`` below 80 %, ``warn`` from 80 %, ``high`` from 95 % or without allowance)
	:rtype: dict[str, object]
	"""
	used = max(int(used), 0)
	maximum = int(maximum)
	if maximum <= 0:
		return {"width": 100, "level": "high"}
	width = min(max(round(used * 100 / maximum), 0), 100)
	if used * 100 >= 95 * maximum:
		level = "high"
	elif used * 100 >= 80 * maximum:
		level = "warn"
	else:
		level = "ok"
	return {"width": width, "level": level}


def _pill(request: Request, trigger: bool = False, fetch: bool = True) -> HTMLResponse:
	"""Render the credits pill for the visitor's current key state.

	:param request: current request
	:type request: Request
	:param trigger: send ``HX-Trigger: credits-changed`` so other pills refresh
	:type trigger: bool
	:param fetch: whether to ask ScrapingBee for the balance (False: "Checking" placeholder)
	:type fetch: bool
	:return: pill fragment
	:rtype: HTMLResponse
	"""
	sid = session_id(request)
	key = key_store.get(sid)
	context: dict[str, object] = {"state": "none", "masked": None if key is None else mask_key(key)}
	if key is not None and not fetch:
		context["state"] = "checking"
	elif key is not None:
		context.update(balance_state(request, key))
		if context["state"] == "ok":
			context["gauge"] = credit_gauge(context["used"], context["maximum"])
	response = render(request, "_credits_pill.html", **context)
	if trigger:
		response.headers["HX-Trigger"] = "credits-changed"
	return response


@router.get("/credits", response_class=HTMLResponse)
def credits(request: Request) -> HTMLResponse:
	"""Pill with the credits used so far and a gauge (or an invitation to add a key).

	:param request: current request
	:type request: Request
	:return: pill fragment
	:rtype: HTMLResponse
	"""
	return _pill(request)


def key_form_slot(raw: str | None) -> str:
	"""Id of the element the key form lives in (its error answer is swapped back there).

	:param raw: submitted slot id
	:type raw: str | None
	:return: ``raw`` if it is one of ``KEY_FORM_SLOTS``, else the nav's slot
	:rtype: str
	"""
	return raw if raw in KEY_FORM_SLOTS else KEY_FORM_SLOTS[0]


@router.get("/key", response_class=HTMLResponse)
def key_form(request: Request, slot: str = "") -> HTMLResponse:
	"""Inline form to add or remove the key; shows only the masked key.

	:param request: current request
	:type request: Request
	:param slot: id of the element the form is opened in (see ``KEY_FORM_SLOTS``)
	:type slot: str
	:return: form fragment
	:rtype: HTMLResponse
	"""
	return render(request, "_key_form.html", masked=key_store.masked(session_id(request)), slot=key_form_slot(slot))


@router.post("/key", response_class=HTMLResponse, dependencies=[Depends(require_csrf)])
def save_key(
	request: Request, api_key: str = Form("", max_length=500), slot: str = Form("")
) -> HTMLResponse:
	"""Keep the visitor's key in server memory and return the refreshed pill.

	:param request: current request
	:type request: Request
	:param api_key: key as pasted
	:type api_key: str
	:param slot: id of the element the form lives in (see ``KEY_FORM_SLOTS``)
	:type slot: str
	:return: "Checking" pill with ``HX-Trigger: credits-changed`` (the form with an error if empty)
	:rtype: HTMLResponse
	"""
	sid = session_id(request)
	try:
		key_store.set(sid, api_key)
	except ValueError:
		target = key_form_slot(slot)
		response = render(
			request, "_key_form.html", masked=key_store.masked(sid), slot=target, error="Paste your ScrapingBee key first."
		)
		# htmx 2 does not swap 4xx answers, so answer 200 and aim the form at its own slot.
		response.headers["HX-Retarget"] = f"#{target}"
		response.headers["HX-Reswap"] = "innerHTML"
		return response
	# The nav refreshes the balance itself on credits-changed: no second ScrapingBee call here.
	return _pill(request, trigger=True, fetch=False)


@router.post("/key/clear", response_class=HTMLResponse, dependencies=[Depends(require_csrf)])
def clear_key(request: Request) -> HTMLResponse:
	"""Forget the visitor's key and return the refreshed pill.

	:param request: current request
	:type request: Request
	:return: pill fragment with ``HX-Trigger: credits-changed``
	:rtype: HTMLResponse
	"""
	key_store.clear(session_id(request))
	return _pill(request, trigger=True)
