import hashlib
import logging

from foss_booking.engine import hash_token, issue_token, new_token, verify_token


def test_token_is_url_safe_random_and_long():
	a, b = new_token(), new_token()
	assert a != b and len(a) >= 43
	assert all(c.isalnum() or c in "-_" for c in a)


def test_hash_is_sha256_hex_and_never_equals_token():
	token = "abc"
	assert hash_token(token) == hashlib.sha256(b"abc").hexdigest()
	assert hash_token(token) != token and len(hash_token(token)) == 64


def test_verify_right_wrong_and_empty():
	issued = issue_token()
	assert verify_token(issued.token, issued.token_hash)
	assert not verify_token(new_token(), issued.token_hash)
	assert not verify_token(issued.token + "x", issued.token_hash)
	assert not verify_token("", issued.token_hash)
	assert not verify_token(None, issued.token_hash)
	assert not verify_token(issued.token, "")
	assert not verify_token(issued.token, issued.token_hash.upper())


def test_token_is_not_in_repr_str_or_log(caplog):
	issued = issue_token()
	caplog.set_level(logging.DEBUG)
	logging.getLogger("x").info("issued %r", issued)
	assert issued.token not in repr(issued) and issued.token not in str(issued)
	assert issued.token not in caplog.text
	assert issued.token_hash in repr(issued)


def test_verify_rejects_non_str_and_handles_non_ascii():
	issued = issue_token()
	assert not verify_token(issued.token.encode(), issued.token_hash)
	assert not verify_token(issued.token, issued.token_hash.encode())
	assert not verify_token(None, None)
	assert not verify_token(12345, issued.token_hash)
	assert not verify_token("\u043f\u0430\u0440\u043e\u043b\u044c", issued.token_hash)
	assert not verify_token(issued.token, "\u00e9" * 64)
	assert verify_token(
		"\u043f\u0430\u0440\u043e\u043b\u044c", hash_token("\u043f\u0430\u0440\u043e\u043b\u044c")
	)
