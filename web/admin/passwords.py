"""scrypt password hashing for the admin login, standard library only.

Kept free of any web import so ``python -m web.admin_password`` stays light.
Encoded form: ``scrypt$<n>$<r>$<p>$<salt base64>$<hash base64>``.
"""

import base64
import binascii
import hashlib
import hmac
import secrets

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
HASH_BYTES = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024
MAX_PASSWORD_CHARS = 1024

_PREFIX = "scrypt"


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
	"""Raw scrypt digest of ``password``.

	:param password: clear-text password
	:type password: str
	:param salt: random salt
	:type salt: bytes
	:param n: CPU/memory cost (power of two)
	:type n: int
	:param r: block size
	:type r: int
	:param p: parallelism
	:type p: int
	:return: ``HASH_BYTES``-long digest
	:rtype: bytes
	"""
	return hashlib.scrypt(
		password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=HASH_BYTES
	)


def hash_password(password: str) -> str:
	"""Hash ``password`` with scrypt and a fresh 16-byte random salt.

	:param password: clear-text password
	:type password: str
	:return: ``scrypt$16384$8$1$<salt base64>$<hash base64>``
	:rtype: str
	:raises TypeError: if ``password`` is not a string
	"""
	if not isinstance(password, str):
		raise TypeError("password must be a string")
	salt = secrets.token_bytes(SALT_BYTES)
	digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
	salt_b64 = base64.b64encode(salt).decode("ascii")
	digest_b64 = base64.b64encode(digest).decode("ascii")
	return f"{_PREFIX}${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_b64}${digest_b64}"


def _params_ok(n: int, r: int, p: int) -> bool:
	"""Whether scrypt parameters are sane enough to run (bounded memory and time).

	:param n: CPU/memory cost
	:type n: int
	:param r: block size
	:type r: int
	:param p: parallelism
	:type p: int
	:return: whether they may be used
	:rtype: bool
	"""
	if n < 2 or n & (n - 1) or not 1 <= r <= 32 or not 1 <= p <= 16:
		return False
	return 128 * n * r * p <= SCRYPT_MAXMEM // 2


def parse_encoded(encoded: object) -> tuple[int, int, int, bytes, bytes] | None:
	"""Split an encoded hash into its parts, or ``None`` if it is malformed.

	:param encoded: value read from ``ADMIN_PASSWORD_HASH``
	:type encoded: object
	:return: ``(n, r, p, salt, digest)``, or ``None``
	:rtype: tuple[int, int, int, bytes, bytes] | None
	"""
	if not isinstance(encoded, str):
		return None
	parts = encoded.split("$")
	if len(parts) != 6 or parts[0] != _PREFIX:
		return None
	if not all(part.isdigit() and part.isascii() for part in parts[1:4]):
		return None
	n, r, p = (int(part) for part in parts[1:4])
	if not _params_ok(n, r, p):
		return None
	try:
		salt = base64.b64decode(parts[4], validate=True)
		digest = base64.b64decode(parts[5], validate=True)
	except (binascii.Error, ValueError):
		return None
	if len(salt) < SALT_BYTES or len(digest) != HASH_BYTES:
		return None
	return n, r, p, salt, digest


def verify_password(password: object, encoded: object) -> bool:
	"""Check ``password`` against an encoded hash, in constant time. Never raises.

	:param password: password typed in the login form
	:type password: object
	:param encoded: value read from ``ADMIN_PASSWORD_HASH``
	:type encoded: object
	:return: ``True`` only for the right password and a well-formed hash
	:rtype: bool
	"""
	parsed = parse_encoded(encoded)
	if parsed is None or not isinstance(password, str) or len(password) > MAX_PASSWORD_CHARS:
		return False
	n, r, p, salt, digest = parsed
	try:
		candidate = _scrypt(password, salt, n, r, p)
	except (ValueError, MemoryError, UnicodeError):
		return False
	return hmac.compare_digest(candidate, digest)
