import time

import pytest

from foss_booking.calendars import fetch
from foss_booking.calendars.fetch import Limits, Response, fetch_feed
from foss_booking.calendars.netguard import FeedError

SECRET = "SECRET-TOKEN-9f3a"
CAL = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"
ICS_TYPE = {"content-type": "text/calendar; charset=utf-8"}


class Resolver:
	"""A fake DNS: `table` maps a name to a list of answers, or to a list of lists (one answer per call)."""

	def __init__(self, table):
		self.table, self.calls = table, []

	def __call__(self, host, port):
		self.calls.append(host)
		answer = self.table[host]
		if answer and isinstance(answer[0], list):
			return answer[min(len(self.calls) - 1, len(answer) - 1)]
		return answer


class Transport:
	"""A fake network: `pages` maps `(host, target)` to a status, headers and body chunks."""

	def __init__(self, pages):
		self.pages, self.calls, self.timeouts = pages, [], []

	def get(self, ip, port, host, target, timeout, total=None, budget=None):
		self.calls.append((ip, port, host, target))
		self.timeouts.append(timeout)
		status, headers, chunks = self.pages[(host, target)]
		chunks = iter(chunks)
		return Response(status, headers, lambda size, seconds: next(chunks, b""))


def page(body=CAL, status=200, headers=None):
	return (status, ICS_TYPE if headers is None else headers, [body.encode()])


def redirect(location, status=302):
	return (status, {"location": location}, [])


def run(url, pages, dns=None, **kwargs):
	dns = dns or {"a.example": ["93.184.216.34"], "b.example": ["8.8.8.8"]}
	resolver, transport = Resolver(dns), Transport(pages)
	return resolver, transport, lambda: fetch_feed(url, resolver=resolver, transport=transport, **kwargs)


def refused(call):
	with pytest.raises(FeedError) as error:
		call()
	return error.value


def test_a_feed_is_fetched_from_the_checked_address_with_the_name_as_host():
	resolver, transport, call = run(
		f"https://a.example/cal.ics?k={SECRET}", {("a.example", f"/cal.ics?k={SECRET}"): page()}
	)
	assert call() == CAL
	assert transport.calls == [("93.184.216.34", 443, "a.example", f"/cal.ics?k={SECRET}")]
	assert resolver.calls == ["a.example"]


@pytest.mark.parametrize(
	"url",
	[
		"http://a.example/cal.ics",
		"https://user:pw@a.example/cal.ics",
		"https://127.0.0.1/cal.ics",
		"https://[::1]/cal.ics",
		"https://[::ffff:127.0.0.1]/cal.ics",
		"https://169.254.169.254/cal.ics",
		"https://a.example:8443/cal.ics",
	],
)
def test_a_refused_address_never_reaches_dns_or_the_network(url):
	resolver, transport, call = run(url, {})
	refused(call)
	assert resolver.calls == [] and transport.calls == []


@pytest.mark.parametrize(
	"answer",
	[
		["127.0.0.1"],
		["10.0.0.5"],
		["169.254.169.254"],
		["::1"],
		["::ffff:127.0.0.1"],
		["8.8.8.8", "192.168.0.9"],
		[],
	],
)
def test_a_name_that_resolves_to_a_private_address_is_refused(answer):
	_resolver, transport, call = run("https://a.example/c.ics", {}, dns={"a.example": answer})
	assert refused(call).code == "blocked_address"
	assert transport.calls == []


def test_the_name_is_resolved_once_and_the_connection_goes_to_that_answer():
	"""DNS rebinding: the second answer (private) is never asked for."""
	dns = {"a.example": [["93.184.216.34"], ["127.0.0.1"]]}
	resolver, transport, call = run("https://a.example/c.ics", {("a.example", "/c.ics"): page()}, dns=dns)
	assert call() == CAL
	assert resolver.calls == ["a.example"] and transport.calls[0][0] == "93.184.216.34"


def test_a_redirect_is_followed_and_every_hop_is_checked_again():
	pages = {("a.example", "/c.ics"): redirect("https://b.example/x.ics"), ("b.example", "/x.ics"): page()}
	resolver, transport, call = run("https://a.example/c.ics", pages)
	assert call() == CAL
	assert [c[0] for c in transport.calls] == ["93.184.216.34", "8.8.8.8"] and resolver.calls == [
		"a.example",
		"b.example",
	]


def test_a_relative_redirect_stays_on_the_host():
	pages = {("a.example", "/c.ics"): redirect("/other/c.ics", 301), ("a.example", "/other/c.ics"): page()}
	assert run("https://a.example/c.ics", pages)[2]() == CAL


@pytest.mark.parametrize(
	("location", "code"),
	[
		("http://b.example/x.ics", "not_https"),
		("https://127.0.0.1/x.ics", "blocked_address"),
		("https://[::ffff:127.0.0.1]/x.ics", "blocked_address"),
		("https://169.254.169.254/latest", "blocked_address"),
		("https://user:pw@b.example/x.ics", "credentials"),
		("https://private.example/x.ics", "blocked_address"),
		("https://b.example:8080/x.ics", "bad_port"),
	],
)
def test_a_redirect_to_a_refused_address_is_refused(location, code):
	dns = {"a.example": ["93.184.216.34"], "b.example": ["8.8.8.8"], "private.example": ["10.0.0.1"]}
	pages = {("a.example", "/c.ics"): redirect(location)}
	_resolver, transport, call = run("https://a.example/c.ics", pages, dns=dns)
	assert refused(call).code == code
	assert len(transport.calls) == 1  # the second hop was never connected to


def test_three_redirects_are_followed_and_the_fourth_is_refused():
	pages = {("a.example", f"/{i}"): redirect(f"/{i + 1}") for i in range(10)}
	pages[("a.example", "/3")] = page()
	assert run("https://a.example/0", pages)[2]() == CAL
	pages[("a.example", "/3")] = redirect("/4")
	pages[("a.example", "/4")] = page()
	_resolver, transport, call = run("https://a.example/0", pages)
	assert refused(call).code == "too_many_redirects" and len(transport.calls) == 4


def test_a_redirect_loop_ends():
	pages = {("a.example", "/a"): redirect("/b"), ("a.example", "/b"): redirect("/a")}
	assert refused(run("https://a.example/a", pages)[2]).code == "too_many_redirects"


def test_a_redirect_without_a_location_is_refused():
	assert refused(run("https://a.example/a", {("a.example", "/a"): (302, {}, [])})[2]).code == "bad_status"


@pytest.mark.parametrize("status", [204, 301 + 100, 401, 403, 404, 429, 500, 503])
def test_only_status_200_is_a_calendar(status):
	pages = {("a.example", "/c.ics"): (status, ICS_TYPE, [CAL.encode()])}
	assert refused(run("https://a.example/c.ics", pages)[2]).code == "bad_status"


@pytest.mark.parametrize(
	("headers", "ok"),
	[
		({"content-type": "text/calendar"}, True),
		({"content-type": "text/calendar; charset=UTF-8"}, True),
		({"content-type": "TEXT/CALENDAR"}, True),
		({"content-type": "text/x-vcalendar"}, True),
		({"content-type": "application/ics"}, True),
		({"content-type": "text/plain; charset=utf-8"}, True),
		({"content-type": "application/octet-stream"}, True),
		({}, True),
		({"content-type": "text/html; charset=utf-8"}, False),
		({"content-type": "application/json"}, False),
		({"content-type": "image/png"}, False),
		({"content-type": "application/xml"}, False),
	],
)
def test_the_content_type_of_a_calendar_is_tolerated_and_a_web_page_is_not(headers, ok):
	call = run("https://a.example/c.ics", {("a.example", "/c.ics"): page(headers=headers)})[2]
	if ok:
		assert call() == CAL
	else:
		assert refused(call).code == "bad_type"


def test_a_body_over_the_limit_is_cut_while_it_is_read():
	chunks = [b"x" * 600] * 10
	pages = {("a.example", "/c.ics"): (200, ICS_TYPE, chunks)}
	_resolver, _transport, call = run("https://a.example/c.ics", pages, limits=Limits(max_bytes=2048))
	assert refused(call).code == "too_large"


def test_a_declared_size_over_the_limit_is_refused_before_reading():
	headers = {**ICS_TYPE, "content-length": "99999999"}
	pages = {("a.example", "/c.ics"): (200, headers, [b"never read"])}
	assert refused(run("https://a.example/c.ics", pages)[2]).code == "too_large"


def test_a_body_of_exactly_the_limit_is_accepted():
	body = CAL + " " * (1000 - len(CAL))
	pages = {("a.example", "/c.ics"): (200, ICS_TYPE, [body.encode()[:400], body.encode()[400:]])}
	assert len(run("https://a.example/c.ics", pages, limits=Limits(max_bytes=1000))[2]()) == 1000


def test_a_slow_body_ends_at_the_total_deadline_even_when_every_read_is_fast():
	now = [0.0]

	def slow_read_chunks():
		for _ in range(100):
			now[0] += 3.0  # each chunk arrives inside the per-read timeout, but they add up
			yield b"x"

	chunks = slow_read_chunks()

	class Slow:
		def get(self, ip, port, host, target, timeout, total=None, budget=None):
			return Response(200, ICS_TYPE, lambda size, seconds: next(chunks, b""))

	resolver = Resolver({"a.example": ["93.184.216.34"]})
	error = refused(
		lambda: fetch_feed(
			"https://a.example/c.ics",
			resolver=resolver,
			transport=Slow(),
			limits=Limits(total=10, read=5),
			clock=lambda: now[0],
		)
	)
	assert error.code == "timeout" and now[0] <= 12


def test_each_read_gets_a_timeout_that_never_passes_the_deadline():
	seen, now = [], [0.0]

	def read(size, seconds):
		seen.append(seconds)
		now[0] += 4.0
		return b"" if len(seen) > 3 else b"x"

	class Net:
		def get(self, ip, port, host, target, timeout, total=None, budget=None):
			seen.append(("connect", timeout))
			return Response(200, ICS_TYPE, read)

	resolver = Resolver({"a.example": ["93.184.216.34"]})
	fetch_feed(
		"https://a.example/c.ics",
		resolver=resolver,
		transport=Net(),
		limits=Limits(total=10, read=3),
		clock=lambda: now[0],
	)
	assert seen[0] == ("connect", 3) and seen[1] == 3 and seen[2] == 3 and seen[3] <= 2


def test_a_name_server_that_never_answers_ends_at_the_deadline():
	def hang(host, port):
		time.sleep(2)
		return ["93.184.216.34"]

	started = time.monotonic()
	error = refused(
		lambda: fetch_feed(
			"https://a.example/c.ics", resolver=hang, transport=Transport({}), limits=Limits(total=0.3)
		)
	)
	assert error.code == "timeout" and time.monotonic() - started < 1.5


def test_a_bom_is_removed_and_bad_utf8_does_not_raise():
	pages = {("a.example", "/c.ics"): (200, ICS_TYPE, ["﻿BEGIN:VCALENDAR".encode(), b"\xff\xfe"])}
	text = run("https://a.example/c.ics", pages)[2]()
	assert text.startswith("BEGIN:VCALENDAR") and "�" in text


def test_an_error_never_holds_the_address_or_any_part_of_the_response():
	"""The address is a secret (plan 3.2): not in the exception text, not in its repr, not in its chain."""
	cases = [
		(f"http://a.example/cal.ics?k={SECRET}", {}, None),
		(f"https://u:p@a.example/cal.ics?k={SECRET}", {}, None),
		(f"https://127.0.0.1/cal.ics?k={SECRET}", {}, None),
		(
			f"https://a.example/cal.ics?k={SECRET}",
			{("a.example", f"/cal.ics?k={SECRET}"): redirect(f"https://127.0.0.1/{SECRET}")},
			None,
		),
		(
			f"https://a.example/cal.ics?k={SECRET}",
			{("a.example", f"/cal.ics?k={SECRET}"): (500, {}, [SECRET.encode()])},
			None,
		),
		(
			f"https://a.example/cal.ics?k={SECRET}",
			{("a.example", f"/cal.ics?k={SECRET}"): page(SECRET, headers={"content-type": "text/html"})},
			None,
		),
		(
			f"https://a.example/cal.ics?k={SECRET}",
			{("a.example", f"/cal.ics?k={SECRET}"): (200, ICS_TYPE, [SECRET.encode() * 999])},
			Limits(max_bytes=100),
		),
		(f"https://nx.example/cal.ics?k={SECRET}", {}, None),
	]
	for url, pages, limits in cases:
		dns = {"a.example": ["93.184.216.34"], "nx.example": []}
		_resolver, _transport, call = run(url, pages, dns=dns, limits=limits or fetch.DEFAULT)
		error = refused(call)
		shown = f"{error} {error!r} {error.args} {error.template} {error.params}"
		assert SECRET not in shown and "a.example" not in shown and "127.0.0.1" not in shown


def test_the_user_agent_and_the_limits_are_fixed():
	assert fetch.USER_AGENT == "foss-booking-calendar-feed/1"
	assert fetch.DEFAULT == Limits(max_bytes=2 * 1024 * 1024, total=10.0, read=3.0, redirects=3)
	assert fetch.SHORT.total < fetch.DEFAULT.total and fetch.SHORT.redirects == 3


def test_the_default_transport_is_https_with_a_verifying_context():
	import inspect

	source = inspect.getsource(fetch.HttpsTransport.get)
	assert "ssl.create_default_context()" in source and "server_hostname=host" in source
	assert "Accept-Encoding" in source and "identity" in source
	assert "cookie" not in source.lower()


def test_an_idn_feed_is_fetched_by_its_punycode_name():
	name = "xn--80a1acn3a.xn--j1amh"
	resolver, transport, call = run(
		"https://пошта.укр/ok.ics", {(name, "/ok.ics"): page()}, dns={name: ["93.184.216.34"]}
	)
	assert call() == CAL and resolver.calls == [name] and transport.calls[0][2] == name


def test_a_refused_idn_name_is_a_clean_error():
	assert refused(run("https://a..b/ok.ics", {})[2]).code == "bad_url"


def test_the_budget_counts_what_is_read_through_the_socket_wrapper():
	import io

	owner = fetch._Limited(type("S", (), {"makefile": lambda self, *a, **k: io.BytesIO(b"abc\ndefgh")})(), 6)
	reader = owner.makefile("rb")
	assert reader.readline() == b"abc\n"
	with pytest.raises(fetch._OverBudget):
		reader.read(5)


def test_the_transport_gets_the_remaining_time_and_a_byte_budget():
	seen = []

	class Net:
		def get(self, ip, port, host, target, timeout, total=None, budget=None):
			seen.append((timeout, total, budget))
			chunks = iter([CAL.encode()])
			return Response(200, ICS_TYPE, lambda size, seconds: next(chunks, b""))

	resolver = Resolver({"a.example": ["93.184.216.34"]})
	limits = Limits(total=10, read=3, max_bytes=1000)
	fetch_feed("https://a.example/c.ics", resolver=resolver, transport=Net(), limits=limits)
	timeout, total, budget = seen[0]
	assert timeout == 3 and 9 < total <= 10 and budget == 2 * 1000 + fetch.HEADER_BUDGET
