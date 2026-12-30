"""Point d'entrée de mesure ``POST /t`` : répond toujours 204, sans rien renvoyer."""

import asyncio
import time
from dataclasses import replace
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response
from starlette.requests import ClientDisconnect

from web.analytics.events import MAX_BODY, is_bot, parse_beacon
from web.analytics.service import get_analytics
from web.rate_limit import SlidingWindowLimiter, acquire_all, client_key

router = APIRouter()

ADMIN_SESSION_SECONDS = 12 * 3600
EVENTS_PER_VISIT_PER_MINUTE = 120
EVENTS_PER_CLIENT_PER_MINUTE = 600

visit_limiter = SlidingWindowLimiter(EVENTS_PER_VISIT_PER_MINUTE, 60)
client_limiter = SlidingWindowLimiter(EVENTS_PER_CLIENT_PER_MINUTE, 60)


def _is_admin_session(request: Request) -> bool:
	"""Vrai si la session porte une connexion admin de moins de 12 h (``admin_at``).

	:param request: requête en cours
	:type request: Request
	:return: vrai pour une session admin valide
	:rtype: bool
	"""
	admin_at = request.session.get("admin_at")
	if isinstance(admin_at, bool) or not isinstance(admin_at, int | float):
		return False
	return 0 <= time.time() - admin_at < ADMIN_SESSION_SECONDS


def _same_origin(request: Request) -> bool:
	"""Vrai si ``Origin`` désigne l'hôte du site, ou si ``Sec-Fetch-Site`` vaut ``same-origin``.

	:param request: requête en cours
	:type request: Request
	:return: vrai si la requête vient du site lui-même
	:rtype: bool
	"""
	if request.headers.get("sec-fetch-site", "").lower() == "same-origin":
		return True
	origin = request.headers.get("origin")
	host = request.headers.get("host")
	if not origin or not host:
		return False
	try:
		parts = urlsplit(origin)
	except ValueError:
		return False
	if parts.scheme not in ("http", "https") or not parts.netloc:
		return False
	return parts.netloc.lower() == host.strip().lower()


def _opted_out(request: Request) -> bool:
	"""Vrai si le visiteur demande à ne pas être suivi (``DNT: 1`` ou ``Sec-GPC: 1``).

	:param request: requête en cours
	:type request: Request
	:return: vrai si la mesure doit être ignorée
	:rtype: bool
	"""
	return request.headers.get("dnt", "").strip() == "1" or request.headers.get("sec-gpc", "").strip() == "1"


async def _read_capped(request: Request, limit: int) -> bytes | None:
	"""Lit le corps sans dépasser ``limit`` octets.

	:param request: requête en cours
	:type request: Request
	:param limit: taille maximale acceptée
	:type limit: int
	:return: le corps, ou ``None`` s'il est trop gros ou si le client s'est déconnecté
	:rtype: bytes | None
	"""
	length = request.headers.get("content-length", "")
	if length.isdigit() and int(length) > limit:
		return None
	body = bytearray()
	try:
		async for chunk in request.stream():
			body += chunk
			if len(body) > limit:
				return None
	except ClientDisconnect:
		return None
	return bytes(body)


@router.post("/t", status_code=204, include_in_schema=False)
async def track(request: Request) -> Response:
	"""Reçoit un lot d'événements de mesure ; tout refus est silencieux.

	:param request: requête en cours
	:type request: Request
	:return: réponse 204 vide
	:rtype: Response
	"""
	if (
		not _same_origin(request)
		or _opted_out(request)
		or is_bot(request.headers.get("user-agent"))
		or _is_admin_session(request)
	):
		return Response(status_code=204)
	raw = await _read_capped(request, MAX_BODY)
	beacon = parse_beacon(raw) if raw is not None else None
	if beacon is None:
		return Response(status_code=204)
	client = client_key(request.client.host if request.client else None)
	accepted: list[dict] = []
	limited = False
	for event in beacon.events:
		if acquire_all([(visit_limiter, beacon.visit_id), (client_limiter, client)]) is not None:
			limited = True
			break
		accepted.append(event)
	analytics = get_analytics()
	if accepted:
		await asyncio.to_thread(analytics.handle_beacon, replace(beacon, events=accepted))
	if limited:
		await asyncio.to_thread(analytics.incident, "rate_limited", "info", "/t", "Tracking event limit reached")
	return Response(status_code=204)
