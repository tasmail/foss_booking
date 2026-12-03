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


class HttpsTransport:
	"""One GET over TLS to an ADDRESS. `connector((ip, port), timeout)` makes the TCP connection (a test maps a
	documentation address to its local server there); `ssl_context` verifies the certificate against the NAME (a test
	passes a context that trusts its own CA). No proxy is ever used and no cookie is sent or kept."""

	def __init__(self, connector=default_connector, ssl_context=None):
		self.connector = connector
		self.ssl_context = ssl_context

	def get(self, ip, port, host, target, timeout):
		try:
			sock = self.connector((ip, port), timeout)
		except TimeoutError as exc:
			raise FeedError("timeout") from exc
		except OSError as exc:
			raise FeedError("connect") from exc
		conn = None
		try:
			context = self.ssl_context or ssl.create_default_context()
			sock.settimeout(timeout)
			conn = http.client.HTTPSConnection(host, port, timeout=timeout)
			tls = context.wrap_socket(sock, server_hostname=host)
			conn.sock = tls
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
			sock.close()
			raise FeedError("timeout") from exc
		except ssl.SSLError as exc:
			sock.close()
			raise FeedError("tls") from exc
		except (OSError, http.client.HTTPException) as exc:
			sock.close()
			raise FeedError("connect") from exc

		def read(size, seconds):
			tls.settimeout(max(seconds, 0.05))
			try:
				return response.read1(size)
			except TimeoutError as exc:
				raise FeedError("timeout") from exc
			except (OSError, http.client.HTTPException) as exc:
				raise FeedError("connect") from exc

		return Response(
			response.status, {key.lower(): value for key, value in response.getheaders()}, read, conn.close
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
		response = transport.get(ip, HTTPS_PORT, host, target, min(limits.read, left))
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
