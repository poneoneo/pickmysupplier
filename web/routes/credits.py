"""The nav's remaining-credits pill and the ScrapingBee key form.

The key goes from the form into server memory (``web.keys``) and is never
rendered, logged or put in a URL; only its masked form is shown.
"""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from loguru import logger

from sourcing_intel_cli.proxies_providers import ScrapingBeeKeyError
from sourcing_intel_cli.scrapingbee_usage import fetch_credit_balance
from web.keys import key_store
from web.rendering import render
from web.sessions import require_csrf, session_id

router = APIRouter()

QUOTA_MESSAGE = (
	"Your ScrapingBee key has no credits left. Check your ScrapingBee dashboard, free credits are limited."
)
INVALID_MESSAGE = (
	"Your ScrapingBee key was refused (invalid, expired, or revoked). "
	"Copy it again from your ScrapingBee dashboard."
)


def _pill(request: Request, trigger: bool = False) -> HTMLResponse:
	"""Render the credits pill for the visitor's current key state.

	:param request: current request
	:type request: Request
	:param trigger: send ``HX-Trigger: credits-changed`` so other pills refresh
	:type trigger: bool
	:return: pill fragment
	:rtype: HTMLResponse
	"""
	sid = session_id(request)
	key = key_store.get(sid)
	context: dict[str, object] = {"state": "none", "masked": key_store.masked(sid)}
	if key is not None:
		try:
			balance = fetch_credit_balance(key)
		except ScrapingBeeKeyError as error:
			context["state"] = "refused"
			context["reason"] = QUOTA_MESSAGE if error.reason == "quota" else INVALID_MESSAGE
		except RuntimeError:
			logger.warning("ScrapingBee credit balance unavailable")
			context["state"] = "unavailable"
		else:
			context.update(state="ok", remaining=balance.remaining, maximum=balance.max_credits)
	response = render(request, "_credits_pill.html", **context)
	if trigger:
		response.headers["HX-Trigger"] = "credits-changed"
	return response


@router.get("/credits", response_class=HTMLResponse)
def credits(request: Request) -> HTMLResponse:
	"""Pill with the remaining credits (or an invitation to add a key).

	:param request: current request
	:type request: Request
	:return: pill fragment
	:rtype: HTMLResponse
	"""
	return _pill(request)


@router.get("/key", response_class=HTMLResponse)
def key_form(request: Request) -> HTMLResponse:
	"""Inline form to add or remove the key; shows only the masked key.

	:param request: current request
	:type request: Request
	:return: form fragment
	:rtype: HTMLResponse
	"""
	return render(request, "_key_form.html", masked=key_store.masked(session_id(request)))


@router.post("/key", response_class=HTMLResponse, dependencies=[Depends(require_csrf)])
def save_key(request: Request, api_key: str = Form("", max_length=500)) -> HTMLResponse:
	"""Keep the visitor's key in server memory and return the refreshed pill.

	:param request: current request
	:type request: Request
	:param api_key: key as pasted
	:type api_key: str
	:return: pill fragment with ``HX-Trigger: credits-changed`` (400 and the form if empty)
	:rtype: HTMLResponse
	"""
	sid = session_id(request)
	try:
		key_store.set(sid, api_key)
	except ValueError:
		response = render(
			request, "_key_form.html", masked=key_store.masked(sid), error="Paste your ScrapingBee key first."
		)
		response.status_code = 400
		return response
	return _pill(request, trigger=True)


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
