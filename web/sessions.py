"""Anonymous signed-cookie sessions and CSRF protection."""

import hashlib
import hmac
import secrets

from fastapi import HTTPException, Request


def session_id(request: Request) -> str:
	"""Return the visitor's session id, creating it on first use.

	Only this id lives in the signed Starlette session cookie.

	:param request: current request
	:type request: Request
	:return: 12-character hex session id
	:rtype: str
	"""
	sid = request.session.get("sid")
	if not isinstance(sid, str) or len(sid) != 12:
		sid = secrets.token_hex(6)
		request.session["sid"] = sid
	return sid


def _token_for(secret_key: str, sid: str) -> str:
	"""HMAC-SHA256 of the session id, hex-encoded.

	:param secret_key: application secret
	:type secret_key: str
	:param sid: session id
	:type sid: str
	:return: hex digest
	:rtype: str
	"""
	return hmac.new(secret_key.encode(), sid.encode(), hashlib.sha256).hexdigest()


def csrf_token(request: Request) -> str:
	"""CSRF token bound to the visitor's session.

	:param request: current request
	:type request: Request
	:return: hex token
	:rtype: str
	"""
	return _token_for(request.app.state.secret_key, session_id(request))


async def require_csrf(request: Request) -> None:
	"""Dependency: reject the request (403) unless it carries a valid CSRF token.

	The token is read from the ``csrf_token`` form field or the ``X-CSRF-Token`` header.

	:param request: current request
	:type request: Request
	:return: None
	:rtype: None
	"""
	supplied = request.headers.get("X-CSRF-Token")
	if not supplied:
		content_type = request.headers.get("content-type", "")
		if content_type.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
			form = await request.form()
			value = form.get("csrf_token")
			supplied = value if isinstance(value, str) else None
	if not supplied or not hmac.compare_digest(supplied.encode(), csrf_token(request).encode()):
		raise HTTPException(status_code=403, detail="Invalid CSRF token")
