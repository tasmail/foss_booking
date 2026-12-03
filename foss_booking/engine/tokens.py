"""Token helpers: a random url-safe token, a SHA-256 hash for storage, a constant-time check. Standard library only.

Only the hash is stored (`Booking.token_hash`); the token itself exists in the e-mail link. A token is never logged and
never part of a `repr`.
"""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass, field


def new_token():
	"""Return a random url-safe token (`secrets.token_urlsafe(32)`, 256 bits of entropy)."""
	return secrets.token_urlsafe(32)


def hash_token(token):
	"""Return the SHA-256 of the token as 64 lower-case hex characters."""
	return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_token(token, stored_hash):
	"""Return True when the str `token` hashes to the str `stored_hash`; compared as bytes in constant time.

	Anything that is not a non-empty str (None, bytes, numbers) gives False; non-ASCII text is fine."""
	if not isinstance(token, str) or not isinstance(stored_hash, str) or not token or not stored_hash:
		return False
	return hmac.compare_digest(hash_token(token).encode("utf-8"), stored_hash.encode("utf-8"))


@dataclass(frozen=True)
class IssuedToken:
	"""A new token and its hash. `token` is excluded from `repr`; keep it out of logs."""

	token: str = field(repr=False)
	token_hash: str


def issue_token():
	"""Return an `IssuedToken`: send `.token` to the booker, store `.token_hash`."""
	token = new_token()
	return IssuedToken(token=token, token_hash=hash_token(token))


def new_public_id():
	"""Return a random 12-character lower-case base32 id, safe to show (the `Booking.public_id`)."""
	return base64.b32encode(secrets.token_bytes(8)).decode("ascii")[:12].lower()
