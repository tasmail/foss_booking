"""The SSRF-safe fetcher of a calendar feed (plan 3.2, finding 2). No Frappe; the network layer is injectable.

Rules: `https` only; the host is resolved ONCE per hop, every answer must be a public address (`netguard`), and the
connection goes to the checked ADDRESS (the name only travels as the TLS server name and the Host header), so the name
cannot change its answer between the check and the connect (DNS rebinding); at most `max_redirects` redirects and
every hop is checked again from the scheme on; no proxy, no cookies, no credentials, a fixed user agent; a total
deadline and a per-read timeout; the body is read in chunks and cut at `max_bytes`; only the content types of a calendar
are accepted. Nothing here ever puts the address or any part of the response into an error.

`fetch_feed(url, resolver=None, transport=None, limits=DEFAULT)` returns the text of the calendar. The default
`transport` is `HttpsTransport`; a test injects a fake transport, or `HttpsTransport(connector, ssl_context)` with a
test CA, but there is NO product setting that relaxes any rule.
"""

import http.client
import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from urllib.parse import urljoin

from foss_booking.calendars.netguard import HTTPS_PORT, FeedError, check_addresses, check_url

USER_AGENT = "foss-booking-calendar-feed/1"
ACCEPT = "text/calendar, text/plain;q=0.5, */*;q=0.1"
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
CALENDAR_TYPES = frozenset(
	{
		"text/calendar",
		"text/x-vcalendar",
		"application/ics",
		"application/x-ics",
		"text/plain",
		"application/octet-stream",
		"binary/octet-stream",
		"",  # no Content-Type at all
	}
)
CHUNK = 64 * 1024
HEADER_BUDGET = (
	64 * 1024
)  # raw bytes allowed for the status line, the headers and the chunk lines, on top of 2x the body


@dataclass(frozen=True)
class Limits:
	"""`total` and `read` are seconds; `redirects` is the number of redirects followed."""

	max_bytes: int = 2 * 1024 * 1024
	total: float = 10.0
	read: float = 3.0
	redirects: int = 3


DEFAULT = Limits()
SHORT = Limits(total=4.0, read=2.0)  # the re-check inside a booking request


class Response:
	"""What a transport returns: `status`, `headers` (lower-case names), `read(size, timeout)` -> bytes (b"" at the
	end), `close()`."""

	def __init__(self, status, headers, read, close=lambda: None):
		self.status, self.headers, self.read, self.close = status, headers, read, close


def system_resolver(host, port):
	"""The addresses of a name (text), from the system resolver; a failure is `FeedError("dns")`."""
	try:
		found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
	except (socket.gaierror, UnicodeError, OSError) as exc:
		raise FeedError("dns") from exc
	return list(dict.fromkeys(item[4][0].split("%", 1)[0] for item in found))


def default_connector(address, timeout):
	return socket.create_connection(address, timeout)


class _OverBudget(Exception):
	"""The response sent more raw bytes (headers, chunk lines, body) than the budget allows."""


class _Counted:
	"""A file object that counts what is read through it against the owner's budget."""

	def __init__(self, fp, owner):
		self._fp, self._owner = fp, owner

	def _take(self, size):
		self._owner.left -= size
		if self._owner.left < 0:
			raise _OverBudget
		return size

	def read(self, *args):
		data = self._fp.read(*args)
		self._take(len(data or b""))
		return data

	def read1(self, *args):
		data = self._fp.read1(*args)
		self._take(len(data))
		return data

	def readline(self, *args):
		data = self._fp.readline(*args)
		self._take(len(data))
		return data

	def readinto(self, buffer):
		count = self._fp.readinto(buffer)
		self._take(count or 0)
		return count

	def __getattr__(self, name):
		return getattr(self._fp, name)


class _Limited:
	"""A socket stand-in for `http.client`: everything read from it counts against `left` bytes."""

	def __init__(self, sock, left):
		self._sock, self.left = sock, left

	def makefile(self, *args, **kwargs):
		return _Counted(self._sock.makefile(*args, **kwargs), self)

	def __getattr__(self, name):
		return getattr(self._sock, name)


class HttpsTransport:
	"""One GET over TLS to an ADDRESS. `connector((ip, port), timeout)` makes the TCP connection (a test maps a
	documentation address to its local server there); `ssl_context` verifies the certificate against the NAME (a test
	passes a context that trusts its own CA). No proxy is ever used (the environment's HTTP(S)_PROXY is ignored) and no
	cookie is sent or kept.

	Three limits hold for the WHOLE exchange, the TLS handshake, the response headers and the chunk lines included:
	`timeout` for one blocking read, `total` seconds enforced by a watchdog that shuts the socket down (a server that
	drips one byte at a time cannot outlast it), and `budget` raw bytes read (headers, chunk lines and body together)."""

	def __init__(self, connector=default_connector, ssl_context=None):
		self.connector = connector
		self.ssl_context = ssl_context

	def get(self, ip, port, host, target, timeout, total=None, budget=None):
		try:
			sock = self.connector((ip, port), timeout)
		except TimeoutError as exc:
			raise FeedError("timeout") from exc
		except OSError as exc:
			raise FeedError("connect") from exc
		state, timer, conn = {"expired": False}, None, None

		def cleanup():
			if timer:
				timer.cancel()
			if conn:
				conn.close()
			sock.close()

		def failure(default):
			cleanup()
			return FeedError("timeout" if state["expired"] else default)

		try:
			context = self.ssl_context or ssl.create_default_context()
			sock.settimeout(timeout)
			tls = context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
			if total is not None:

				def expire():
					state["expired"] = True
					try:  # the base-class call: shuts the descriptor down without touching the TLS state
						socket.socket.shutdown(tls, socket.SHUT_RDWR)
					except OSError:
						pass

				timer = threading.Timer(max(total, 0.05), expire)
				timer.daemon = True
				timer.start()
			tls.do_handshake()
			conn = http.client.HTTPSConnection(host, port, timeout=timeout)
			conn.sock = _Limited(tls, budget) if budget else tls
			conn.request(
				"GET",
				target,
				headers={
					"Host": host,
					"User-Agent": USER_AGENT,
					"Accept": ACCEPT,
					"Accept-Encoding": "identity",
					"Connection": "close",
				},
			)
			response = conn.getresponse()
		except TimeoutError as exc:
			raise failure("timeout") from exc
		except ssl.SSLError as exc:
			raise failure("tls") from exc
		except UnicodeError as exc:
			raise failure("bad_url") from exc
		except _OverBudget as exc:
			raise failure("too_large") from exc
		except (OSError, http.client.HTTPException) as exc:
			raise failure("connect") from exc

		def read(size, seconds):
			# Python 3.11+ closes the connection with the last byte of the body: the next read is the end, and the socket
			# is gone (a timeout set on it would raise).
			if response.isclosed():
				if state["expired"]:  # the watchdog cut the connection: not a complete body
					raise FeedError("timeout")
				return b""
			tls.settimeout(max(seconds, 0.05))
			try:
				data = response.read1(size)
			except TimeoutError as exc:
				raise FeedError("timeout") from exc
			except _OverBudget as exc:
				raise FeedError("too_large") from exc
			except (OSError, http.client.HTTPException) as exc:
				raise FeedError("timeout" if state["expired"] else "connect") from exc
			if not data and state["expired"]:  # the watchdog cut the connection: not a complete body
				raise FeedError("timeout")
			return data

		return Response(
			response.status,
			{key.lower(): value for key, value in response.getheaders()},
			read,
			cleanup,
		)


def _resolve(resolver, host, seconds):
	"""Resolve in a helper thread, so a name server that never answers cannot hold the job past the deadline."""
	pool = ThreadPoolExecutor(max_workers=1)
	try:
		return pool.submit(resolver, host, HTTPS_PORT).result(timeout=max(seconds, 0.05))
	except FutureTimeout as exc:
		raise FeedError("timeout") from exc
	finally:
		pool.shutdown(wait=False)


def _check_type(headers):
	kind = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()
	if kind not in CALENDAR_TYPES:
		raise FeedError("bad_type")


def _read_body(response, limits, deadline, clock):
	declared = response.headers.get("content-length")
	if declared and declared.isdigit() and int(declared) > limits.max_bytes:
		raise FeedError("too_large")
	body = bytearray()
	while True:
		left = deadline - clock()
		if left <= 0:
			raise FeedError("timeout")
		chunk = response.read(min(CHUNK, limits.max_bytes + 1 - len(body)), min(limits.read, left))
		if not chunk:
			return bytes(body)
		body += chunk
		if len(body) > limits.max_bytes:
			raise FeedError("too_large")


def fetch_feed(url, resolver=None, transport=None, limits=DEFAULT, clock=time.monotonic):
	"""The text of the calendar at `url`, or `FeedError` (a `code` and a fixed message; never the address)."""
	resolver = resolver or system_resolver
	transport = transport or HttpsTransport()
	deadline = clock() + limits.total
	hops = 0
	while True:
		host, target = check_url(url)  # the scheme, the credentials and the port: at EVERY hop
		answers = _resolve(resolver, host, deadline - clock())  # resolved ONCE per hop
		ip = check_addresses(answers)[0]  # every answer must be public; the first one is connected to
		left = deadline - clock()
		if left <= 0:
			raise FeedError("timeout")
		budget = 2 * limits.max_bytes + HEADER_BUDGET
		response = transport.get(ip, HTTPS_PORT, host, target, min(limits.read, left), left, budget)
		try:
			if response.status in REDIRECT_STATUSES:
				location = response.headers.get("location")
				hops += 1
				if not location:
					raise FeedError("bad_status")
				if hops > limits.redirects:
					raise FeedError("too_many_redirects")
				url = urljoin(f"https://{host}{target}", location)
				continue
			if response.status != 200:
				raise FeedError("bad_status")
			_check_type(response.headers)
			return _decode(_read_body(response, limits, deadline, clock))
		finally:
			response.close()


def _decode(body):
	text = body.decode("utf-8", errors="replace")
	return text.removeprefix("﻿")
