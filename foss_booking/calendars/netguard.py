"""The address rules of the feed fetcher (plan 3.2, finding 2). Pure: standard library only, no Frappe.

A feed address is a server-side request to an address a user typed, so only `https://` to the default port, without
credentials, to a PUBLIC internet address is allowed. The host is never judged by its text (`2130706433`, `0x7f.1`
and `localhost.` all resolve to loopback): it is resolved, and every resolved address is classified here.
"""

import ipaddress
from urllib.parse import quote, urlsplit

MAX_URL = 2000
HTTPS_PORT = 443

# the reasons `blocked_reason` gives
UNSPECIFIED, LOOPBACK, LINK_LOCAL, PRIVATE = "unspecified", "loopback", "link_local", "private"
MULTICAST, RESERVED, MAPPED, TRANSITION, NOT_GLOBAL = (
	"multicast",
	"reserved",
	"ipv4_mapped",
	"transition",
	"not_global",
)

_TRANSITION = tuple(
	ipaddress.ip_network(net)
	for net in (
		"64:ff9b::/96",  # NAT64: an IPv4 address inside an IPv6 one
		"64:ff9b:1::/48",
		"2002::/16",  # 6to4
		"2001::/32",  # Teredo
		"100::/64",  # discard-only
	)
)


_EXTRA_BLOCKED = tuple(
	ipaddress.ip_network(net)
	for net in (
		"fec0::/10",  # deprecated site-local IPv6 (not private for every Python version)
		"192.88.99.0/24",  # the old 6to4 relay anycast block
	)
)


class FeedError(Exception):
	"""A refused or failed feed fetch. `code` names the reason; the text is the code, NEVER the address of the feed
	(not a `ValueError`, so no `except ValueError` of a parser can swallow it)."""

	template, params = "", {}

	def __init__(self, code):
		super().__init__(code)
		self.code = self.template = code


def blocked_reason(address):
	"""Why an address (text or `ipaddress` object) must not be connected to, or None when it is public. A text that is
	not an address is `not_global`."""
	try:
		ip = ipaddress.ip_address(address.split("%", 1)[0] if isinstance(address, str) else address)
	except ValueError:
		return NOT_GLOBAL
	if ip.version == 6:
		if ip.ipv4_mapped is not None:
			return MAPPED
		if any(ip in net for net in _TRANSITION):
			return TRANSITION
	if ip.is_unspecified:
		return UNSPECIFIED
	if ip.is_loopback:
		return LOOPBACK
	if ip.is_link_local:
		return LINK_LOCAL
	if any(ip in net for net in _EXTRA_BLOCKED):
		return RESERVED
	if ip.is_multicast:
		return MULTICAST
	if ip.is_reserved:
		return RESERVED
	if ip.is_private:
		return PRIVATE
	if not ip.is_global:
		return NOT_GLOBAL  # for example the shared address space 100.64.0.0/10
	return None


def check_url(url):
	"""Split and check a feed address: `https` only (there is no setting to allow `http`), a host, the default port, no
	user name or password, no control characters, at most `MAX_URL` characters. Returns `(host, path with query)`.
	Raises `FeedError` with the code `not_https`, `credentials`, `bad_url` or `bad_port`; never echoes the address."""
	if not isinstance(url, str) or not url.strip() or len(url) > MAX_URL:
		raise FeedError("bad_url")
	url = url.strip()
	if any(ord(ch) < 33 or ord(ch) == 127 for ch in url):
		raise FeedError("bad_url")
	try:
		parts = urlsplit(url)
		port = parts.port
		host = parts.hostname
	except ValueError as exc:
		raise FeedError("bad_url") from exc
	if parts.scheme.lower() != "https":
		raise FeedError("not_https")
	if parts.username is not None or parts.password is not None or "@" in parts.netloc:
		raise FeedError("credentials")
	if not host:
		raise FeedError("bad_url")
	if port not in (None, HTTPS_PORT):
		raise FeedError("bad_port")
	host = host.rstrip(".").lower()
	try:
		host = host.encode("idna").decode("ascii")  # an internationalised name travels as punycode
	except UnicodeError as exc:
		raise FeedError("bad_url") from exc
	try:
		ipaddress.ip_address(host)
	except ValueError:
		pass  # a name: its answers are checked after the resolution
	else:
		if blocked_reason(host):
			raise FeedError("blocked_address")
	target = parts.path or "/"
	if parts.query:
		target += "?" + parts.query
	return host, quote(target, safe="/?&=%:@+$,;~!*'()[]-._")


def check_addresses(addresses):
	"""All resolved addresses must be public: one private answer rejects the name (a name that has a public and a
	private address is how a rebinding attack is dressed). Returns the list; raises `FeedError("blocked_address")`."""
	if not addresses or any(blocked_reason(address) for address in addresses):
		raise FeedError("blocked_address")
	return list(addresses)


MSG_NOT_HTTPS = "The calendar address must start with https://."
MSG_CREDENTIALS = "The calendar address must not contain a user name or a password."
MSG_BAD_URL = "The calendar address is not valid."
MSG_BLOCKED = "This calendar address is not allowed."
MSG_DNS = "The calendar server was not found."
MSG_CONNECT = "The calendar server could not be reached."
MSG_TLS = "The secure connection to the calendar server failed."
MSG_TIMEOUT = "The calendar server did not answer in time."
MSG_REDIRECTS = "The calendar address sends the request on too many times."
MSG_TOO_LARGE = "The calendar file is too large."
MSG_STATUS = "The calendar server refused the request."
MSG_NOT_CALENDAR = "The address does not give a calendar file."
MSG_TOO_BIG = "The calendar has too many events."
MSG_NO_URL = "The calendar address is not set."
MSG_UNEXPECTED = "The calendar could not be read."
MSG_SKIPPED = "{count} events of the calendar could not be read and are ignored."
# the text of each failure code; a failure is shown to the owner with this text and nothing of the request
MESSAGES = {
	"not_https": MSG_NOT_HTTPS,
	"credentials": MSG_CREDENTIALS,
	"bad_url": MSG_BAD_URL,
	"bad_port": MSG_BAD_URL,
	"blocked_address": MSG_BLOCKED,
	"dns": MSG_DNS,
	"connect": MSG_CONNECT,
	"tls": MSG_TLS,
	"timeout": MSG_TIMEOUT,
	"too_many_redirects": MSG_REDIRECTS,
	"too_large": MSG_TOO_LARGE,
	"bad_status": MSG_STATUS,
	"bad_type": MSG_NOT_CALENDAR,
	"not_calendar": MSG_NOT_CALENDAR,
	"too_big": MSG_TOO_BIG,
	"no_url": MSG_NO_URL,
}


def public_code(code):
	"""The code that is SHOWN to the owner: a name that does not resolve and one that resolves to a refused address look
	the same, so the status is no probe of the internal network."""
	return "connect" if code in ("dns", "blocked_address") else code


def message_for(code):
	"""The English text template of a failure code (translate it with `_()` where it is shown)."""
	return MESSAGES.get(code, MSG_UNEXPECTED)
