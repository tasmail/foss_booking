"""The integration scenarios of M3c: the ICS feed (SSRF matrix, limits, busy time, fail policy, jobs, the re-check of
`book`), the guest data rights (requests, links, export, erasure, concurrency), the retention job and the tz recheck.

Run through `run_all.py` (scenarios `w` to `zc`). Everything is named `ZZ ...`. No packet leaves the container: the feed
names resolve (fake resolver) to a public-looking address and the connector of the injected transport maps it to a local
HTTPS server whose CA only the injected ssl context trusts. Mail goes to the Email Queue and is never flushed.
"""

import functools
import json
import multiprocessing
import os
import statistics
import sys
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import frappe
from common import PREFIX, UTC, booker, connect, insert, local_slot, read_mails, set_settings
from m3c_server import IDN, TEST_IP, Server, calendar, vevent

R = None
N = None
KYIV = "Europe/Kyiv"
SECRET = "SECRETKEY_ZZ_8841"
FEED_URL = f"https://feed.test/feed?key={SECRET}"
SERVER = None
RESOLVER_TABLE = {
	"feed.test": [TEST_IP],
	"rebind.test": [TEST_IP],
	"private.test": ["10.0.0.5"],
	"nx.test": "NXDOMAIN",
	IDN: [TEST_IP],
}
BIG_WAIT = 12
SITE_ARGS = (None, None)


def bind(report, names, site, sites_path):
	global R, N, SITE_ARGS
	R, N, SITE_ARGS = report, names, (site, sites_path)


# --- the server and the injected network layer -------------------------------------------------------------------


def server():
	global SERVER
	if SERVER is None:
		SERVER = Server()
		SERVER.start()
	return SERVER


def stop_server():
	global SERVER
	if SERVER is not None:
		SERVER.stop()
		SERVER = None


def injected(table=None, connector=None):
	"""`(resolver, transport)` that talk to the local server only. `calls` of the resolver are recorded."""
	from foss_booking.calendars import fetch

	srv = server()
	answers = table if table is not None else RESOLVER_TABLE
	calls = []

	def resolver(host, port):
		calls.append(host)
		answer = answers[host]
		if answer == "NXDOMAIN":  # a name server that says: no such name
			from foss_booking.calendars.netguard import FeedError

			raise FeedError("dns")
		if answer and isinstance(
			answer[0], list
		):  # one answer per call of that name: a name that changes its answer
			return answer[min(calls.count(host) - 1, len(answer) - 1)]
		return answer

	resolver.calls = calls
	transport = fetch.HttpsTransport(connector=connector or srv.connect_to, ssl_context=srv.client_context())
	return resolver, transport


def feed_fetcher(**kwargs):
	"""The fetcher `connections.read_feed` uses, with the test network layer."""
	from foss_booking.calendars import fetch

	resolver, transport = injected(**kwargs)
	return functools.partial(fetch.fetch_feed, resolver=resolver, transport=transport)


def attempt(url, limits=None, **kwargs):
	"""Fetch with the test network layer: `(outcome, seconds, resolver)`, the outcome is the text or `code`."""
	from foss_booking.calendars import fetch
	from foss_booking.calendars.netguard import FeedError

	resolver, transport = injected(**kwargs)
	started = time.monotonic()
	try:
		out = fetch.fetch_feed(url, resolver=resolver, transport=transport, limits=limits or fetch.DEFAULT)
	except FeedError as error:
		out = error.code
	return out, time.monotonic() - started, resolver


class NoConnect:
	"""A transport that fails the test when it is used: the request must be refused before any connection."""

	def __init__(self):
		self.used = 0

	def get(self, *args):
		self.used += 1
		raise AssertionError("a connection was attempted")


# --- w: the SSRF matrix and the limits of the fetcher ------------------------------------------------------------


def scenario_w():
	from foss_booking.calendars import fetch
	from foss_booking.calendars.fetch import Limits

	srv = server()
	srv.state["feed"] = calendar(vevent("20270310T100000", "20270310T110000"))
	srv.state["mode"] = "ok"
	feed = "https://feed.test/feed"
	out, _, _ = attempt(feed)
	R.check(
		"w a feed over HTTPS with a certificate of the injected CA is fetched",
		out == srv.state["feed"],
		str(out)[:40],
	)
	R.check(
		"w the request: fixed user agent, Host of the name, no cookie, identity encoding",
		srv.log[-1][1].get("User-Agent") == fetch.USER_AGENT
		and srv.log[-1][1].get("Host") == "feed.test"
		and "Cookie" not in srv.log[-1][1]
		and srv.log[-1][1].get("Accept-Encoding") == "identity",
		srv.log[-1][1],
	)
	# the system's own trust store does not know the test CA: the default transport refuses the certificate
	resolver, transport = injected()
	transport.ssl_context = None
	try:
		fetch.fetch_feed(feed, resolver=resolver, transport=transport)
		out = "fetched"
	except Exception as error:  # noqa: BLE001
		out = getattr(error, "code", repr(error))
	R.check("w a certificate that the default store does not trust is refused (tls)", out == "tls", out)

	matrix = [
		("http://", "http://feed.test/feed", "not_https"),
		("https://127.0.0.1", "https://127.0.0.1/feed", "blocked_address"),
		("https://169.254.169.254", "https://169.254.169.254/latest/meta-data", "blocked_address"),
		("https://[::1]", "https://[::1]/feed", "blocked_address"),
		("https://[::ffff:127.0.0.1]", "https://[::ffff:127.0.0.1]/feed", "blocked_address"),
		("https://[fe80::1]", "https://[fe80::1]/feed", "blocked_address"),
		("https://[fec0::1] (site-local)", "https://[fec0::1]/feed", "blocked_address"),
		("https://192.88.99.1 (6to4 relay)", "https://192.88.99.1/feed", "blocked_address"),
		("https://[::ffff:8.8.8.8] (mapped public)", "https://[::ffff:8.8.8.8]/feed", "blocked_address"),
		("https://10.0.0.5", "https://10.0.0.5/feed", "blocked_address"),
		("credentials in the URL", "https://user:pw@feed.test/feed", "credentials"),
		("a port other than 443", "https://feed.test:8443/feed", "bad_port"),
	]
	for label, url, code in matrix:
		guard = NoConnect()
		try:
			fetch.fetch_feed(url, resolver=lambda h, p: ["8.8.8.8"], transport=guard)
			got = "fetched"
		except Exception as error:  # noqa: BLE001
			got = getattr(error, "code", repr(error))
		R.check(
			f"w SSRF: {label} is refused ({code}) before any connection", got == code and guard.used == 0, got
		)
	for label, url in (
		("2130706433", "https://2130706433/feed"),
		("0x7f.1", "https://0x7f.1/feed"),
		("localhost", "https://localhost/feed"),
	):
		guard = NoConnect()
		try:
			fetch.fetch_feed(url, transport=guard)  # the REAL system resolver
			got = "fetched"
		except Exception as error:  # noqa: BLE001
			got = getattr(error, "code", repr(error))
		R.check(
			f"w SSRF: {label} (real resolver) is never connected to",
			got in ("blocked_address", "dns") and guard.used == 0,
			got,
		)
	before = len(srv.log)
	out, _, _ = attempt("https://private.test/feed")
	R.check(
		"w SSRF: a name that resolves to a private address is refused, no request reached the server",
		out == "blocked_address" and len(srv.log) == before,
		out,
	)
	before = len(srv.log)
	out, _, _ = attempt(
		"https://private.test/feed", table={**RESOLVER_TABLE, "private.test": [TEST_IP, "10.0.0.5"]}
	)
	R.check(
		"w SSRF: a name with a public AND a private answer is refused",
		out == "blocked_address" and len(srv.log) == before,
		out,
	)
	for path, label in (
		("/redir-private", "to https://127.0.0.1"),
		("/redir-meta", "to https://169.254.169.254"),
		("/redir-mapped", "to https://[::ffff:127.0.0.1]"),
		("/redir-http", "to http://"),
		("/redir-private-name", "to a name that resolves to a private address"),
	):
		before = len(srv.log)
		out, _, resolver = attempt(f"https://feed.test{path}")
		R.check(
			f"w SSRF: a redirect {label} is refused and not followed",
			out in ("blocked_address", "not_https") and len(srv.log) == before + 1,
			(out, len(srv.log) - before),
		)
	out, _, resolver = attempt("https://feed.test/r1")
	R.check(
		"w a chain of three redirects is followed, every hop resolved again",
		out == srv.state["feed"] and len(resolver.calls) == 4,
		resolver.calls,
	)
	out, _, _ = attempt("https://feed.test/c1")
	R.check("w a chain of four redirects is refused", out == "too_many_redirects", out)

	# DNS rebinding: the second answer is private; the name is resolved once, the connection goes to the first
	connected = []
	srv.connected = 0
	out, _, resolver = attempt(
		feed,
		table={**RESOLVER_TABLE, "feed.test": [[TEST_IP], ["127.0.0.1"], ["127.0.0.1"]]},
		connector=lambda address, timeout: (connected.append(address), srv.connect_to(address, timeout))[1],
	)
	R.check(
		"w SSRF: a name that changes its answer between check and connect is connected to the CHECKED address once",
		out == srv.state["feed"] and resolver.calls == ["feed.test"] and connected == [(TEST_IP, 443)],
		(resolver.calls, connected),
	)
	out, _, resolver = attempt(
		"https://feed.test/redir-rebind", table={**RESOLVER_TABLE, "rebind.test": [[TEST_IP], ["127.0.0.1"]]}
	)
	R.check(
		"w SSRF: the rebinding name of a redirect hop is pinned the same way", out == srv.state["feed"], out
	)
	out, _, resolver = attempt(
		"https://feed.test/redir-rebind", table={**RESOLVER_TABLE, "rebind.test": [["127.0.0.1"], [TEST_IP]]}
	)
	R.check("w SSRF: a hop whose FIRST answer is private is refused", out == "blocked_address", out)

	srv.sent.clear()
	out, seconds, _ = attempt("https://feed.test/big")
	R.check(
		"w a body over 2 MB is cut while it is read (too_large); the server of 19 MB was stopped early",
		out == "too_large" and srv.sent.get("big", 0) < 8 * 1024 * 1024,
		(out, srv.sent.get("big"), round(seconds, 2)),
	)
	out, seconds, _ = attempt("https://feed.test/slow", Limits(total=3.0, read=2.0))
	R.check(
		"w a slow body ends at the total time limit (timeout)",
		out == "timeout" and seconds < 3 + 1.5,
		(out, round(seconds, 2)),
	)
	for path, label in (
		("/drip-headers", "a header line every 1.2 s"),
		("/drip-byte", "one header byte per second"),
		("/drip-chunk", "a chunk-size line, one byte per second"),
	):
		out, seconds, _ = attempt(f"https://feed.test{path}", Limits(total=4.0, read=2.0))
		R.check(
			f"w the total deadline holds in the header and chunk phase: {label} ends at about 4 s",
			out == "timeout" and 3.5 <= seconds < 6.5,
			(out, round(seconds, 2)),
		)
	out, seconds, _ = attempt("https://feed.test/huge-headers")
	R.check(
		"w 100 header lines of 60 KB exceed the byte budget and are refused fast",
		out == "too_large" and seconds < 5,
		(out, round(seconds, 2)),
	)
	out, _, resolver = attempt("https://пошта.укр/feed")
	R.check(
		"w an IDN host is fetched by its punycode name (TLS name, Host, resolver)",
		out == srv.state["feed"] and resolver.calls == [IDN],
		resolver.calls,
	)
	out, _, _ = attempt("https://a..b/feed")
	R.check("w a bad IDN host is refused cleanly (bad_url)", out == "bad_url", out)
	srv.state["mode"] = "stall"
	out, seconds, _ = attempt(feed, Limits(total=10.0, read=1.0))
	R.check(
		"w a server that stalls ends at the read timeout",
		out == "timeout" and seconds < 3,
		(out, round(seconds, 2)),
	)
	for mode, code in (("500", "bad_status"), ("html", "bad_type")):
		srv.state["mode"] = mode
		out, _, _ = attempt(feed)
		R.check(f"w mode {mode}: {code}", out == code, out)
	srv.state["mode"] = "ok"
	R.check(
		"w the test server never saw a cookie or another agent",
		all("Cookie" not in h and h.get("User-Agent") == fetch.USER_AGENT for _p, h in srv.log),
	)

	out, seconds, _ = attempt("https://feed.test/events100k")
	R.check(
		"w a feed of 100000 events is refused by the size limit, fast",
		out == "too_large" and seconds < 8,
		(out, round(seconds, 2)),
	)
	from foss_booking.calendars import busy

	started = time.monotonic()
	text, _, _ = attempt("https://feed.test/events15k")
	try:
		busy.parse_busy(
			text, datetime(2026, 12, 1, tzinfo=UTC), datetime(2031, 1, 1, tzinfo=UTC), busy.load_zone(KYIV)
		)
		got = "parsed"
	except Exception as error:  # noqa: BLE001
		got = getattr(error, "code", repr(error))
	R.check(
		"w 15000 relevant events are refused as a whole (too_big), not read in part",
		got == "too_big" and time.monotonic() - started < 10,
		got,
	)
	text, _, _ = attempt("https://feed.test/events4k")
	started = time.monotonic()
	result = busy.parse_busy(
		text, datetime(2026, 12, 1, tzinfo=UTC), datetime(2031, 1, 1, tzinfo=UTC), busy.load_zone(KYIV)
	)
	R.check(
		"w 4000 events are read in a few seconds",
		result.events == 4000 and time.monotonic() - started < 6,
		round(time.monotonic() - started, 2),
	)
	big_rule = calendar(
		vevent("19900301T090000", "19900301T093000", "RRULE:FREQ=DAILY;COUNT=1000000", zone=KYIV),
		vevent("20100301T090000", "20100301T093000", "RRULE:FREQ=DAILY", zone=KYIV),
		vevent("20270310T100000", "20270310T110000"),
	)
	started = time.monotonic()
	result = busy.parse_busy(
		big_rule, datetime(2027, 3, 1, tzinfo=UTC), datetime(2027, 6, 1, tzinfo=UTC), busy.load_zone(KYIV)
	)
	R.check(
		"w a huge RRULE is expanded for the horizon only, or skipped with a status; the rest is read",
		result.skipped == {"recurrence_limit": 1}
		and len(result.intervals) >= 90
		and time.monotonic() - started < 3,
		(dict(result.skipped), len(result.intervals), round(time.monotonic() - started, 2)),
	)


# --- fixtures of the feed scenarios ------------------------------------------------------------------------------


def feed_fixtures():
	if "feed_spec" in N:
		return
	N["feed_spec"] = insert(
		"Booking Resource", title=f"{PREFIX} feed anna", schedule=N["week"], capacity=1
	).name
	N["feed_event"] = insert(
		"Booking Offer",
		title=f"{PREFIX} feed single",
		is_published=1,
		duration_minutes=30,
		slot_step_minutes=30,
		min_notice_minutes=0,
		horizon_days=90,
		cancel_cutoff_hours=0,
		reschedule_cutoff_hours=0,
		resources=[{"resource": N["feed_spec"]}],
	).name
	frappe.db.commit()


def new_connection(
	label, policy="Keep serving with the last data and warn", cache=5, link=True, url=FEED_URL, **extra
):
	feed_fixtures()
	conn = insert(
		"Booking Calendar Connection",
		label=f"{PREFIX} {label}",
		provider="ICS feed",
		resource=N["feed_spec"],
		ics_url=url,
		fail_policy=policy,
		cache_minutes=cache,
		**extra,
	)
	if link:
		spec = frappe.get_doc("Booking Resource", N["feed_spec"])
		spec.append("calendar_connections", {"connection": conn.name, "use_for_busy": 1})
		spec.save(ignore_permissions=True)
	frappe.db.commit()
	return conn.name


def slots_on(week, weekday=0):
	"""The start hours (Kyiv, `HH:MM`) the feed service offers on a day."""
	from foss_booking.booking_core import service

	day = local_slot(week, 0, weekday=weekday)
	rows = service.get_free_slots(N["feed_event"], day, day + timedelta(days=1), KYIV)
	return [r["start_visitor"][11:] for r in rows]


def feed_day(week, *busy_hours, tentative=(), transparent=(), cancelled=()):
	"""A feed of the day of `local_slot(week, 0)` (Kyiv): busy hours, a tentative, a free and a cancelled event."""
	base = local_slot(week, 0).astimezone(UTC)
	day = base.astimezone(__import__("zoneinfo").ZoneInfo(KYIV)).strftime("%Y%m%d")

	def one(hour, extra=""):
		return vevent(f"{day}T{hour:02d}0000", f"{day}T{hour:02d}3000", extra, zone=KYIV)

	return calendar(
		*[one(h) for h in busy_hours],
		*[one(h, "STATUS:TENTATIVE") for h in tentative],
		*[one(h, "TRANSP:TRANSPARENT") for h in transparent],
		*[one(h, "STATUS:CANCELLED") for h in cancelled],
	)


def rows_of(conn):
	return frappe.db.count("Booking Busy Interval", {"connection": conn})


def secret_leaks(since):
	"""Where the secret address (or its key) shows up: the connection row, Version, Error Log, Activity Log, Comment."""
	found = []
	columns = frappe.db.sql(
		"select column_name from information_schema.columns where table_schema = database() "
		"and table_name = 'tabBooking Calendar Connection'"
	)
	for (column,) in columns:
		if frappe.db.sql(
			f"select count(*) from `tabBooking Calendar Connection` where `{column}` like %s", f"%{SECRET}%"
		)[0][0]:
			found.append(column)
	for table, column in (
		("Version", "data"),
		("Error Log", "error"),
		("Error Log", "method"),
		("Activity Log", "content"),
		("Comment", "content"),
	):
		if frappe.db.sql(
			f"select count(*) from `tab{table}` where `{column}` like %s and creation >= %s",
			(f"%{SECRET}%", since),
		)[0][0]:
			found.append(f"{table}.{column}")
	return found


# --- x: the feed into the slots, the fail policy, the job, the Desk button, the re-check of book -----------------------


def scenario_x():
	from foss_booking.booking_core import service
	from foss_booking.booking_core.errors import SlotTaken
	from foss_booking.calendars import actions, connections, jobs
	from foss_booking.calendars import fetch as fetch_module

	srv = server()
	feed_fixtures()
	started_at = frappe.utils.now()
	original = connections.fetcher
	connections.fetcher = feed_fetcher()
	week = 5
	try:
		conn = new_connection("x feed")
		doc = frappe.get_doc("Booking Calendar Connection", conn)
		R.check(
			"x the feed address is a Password field: the form shows only stars",
			set(doc.ics_url) <= {"*"} and SECRET not in doc.ics_url,
			doc.ics_url,
		)
		R.check(
			"x the stored address is encrypted: not in the row, readable only by the fetcher",
			connections.feed_url(conn) == FEED_URL and not secret_leaks(started_at),
		)
		base = slots_on(week)
		R.check(
			"x before the first fetch the whole working day is offered",
			"10:00" in base and "11:00" in base and "12:00" in base and "13:00" in base,
			base,
		)
		srv.state["feed"] = feed_day(week, 10, tentative=(12,), transparent=(11,), cancelled=(13,))
		srv.state["mode"] = "ok"
		R.check(
			"x refresh: the feed is read and stored",
			connections.refresh(conn) is None and rows_of(conn) == 2,
			rows_of(conn),
		)
		now_doc = frappe.get_doc("Booking Calendar Connection", conn)
		R.check(
			"x status Connected, last success set, no error",
			now_doc.status == "Connected"
			and now_doc.last_success
			and not now_doc.last_error
			and now_doc.error_count == 0,
		)
		offered = slots_on(week)
		R.check("x a busy event blocks its slot", "10:00" not in offered, offered)
		R.check("x a TRANSPARENT event does not block (11:00)", "11:00" in offered, offered)
		R.check("x a CANCELLED event does not block (13:00)", "13:00" in offered, offered)
		R.check("x a TENTATIVE event blocks by default (12:00)", "12:00" not in offered, offered)
		frappe.db.set_value("Booking Calendar Connection", conn, "tentative_busy", 0)
		frappe.db.commit()
		connections.refresh(conn)
		R.check(
			"x with 'tentative events are busy' off the tentative slot is offered",
			"12:00" in slots_on(week),
			slots_on(week),
		)
		srv.state["feed"] = feed_day(week, 14)
		connections.refresh(conn)
		offered = slots_on(week)
		R.check(
			"x a new fetch REPLACES the rows (one interval now) and frees the old slot",
			rows_of(conn) == 1 and "10:00" in offered and "14:00" not in offered,
			(rows_of(conn), offered),
		)

		# a failing feed: the status shows it, the old data stays, nothing shows the address
		srv.state["mode"] = "500"
		code = connections.refresh(conn)
		doc = frappe.get_doc("Booking Calendar Connection", conn)
		R.check(
			"x a failing feed: code bad_status, status Needs attention, last_error a fixed text",
			code == "bad_status"
			and doc.status == "Needs attention"
			and doc.last_error
			and doc.error_count == 1,
			(code, doc.status, doc.last_error),
		)
		R.check(
			"x the last_error and every row never hold the address, its key or the host",
			not secret_leaks(started_at) and "feed.test" not in (doc.last_error or ""),
			secret_leaks(started_at),
		)
		R.check(
			"x policy 'keep serving': the last data still blocks the slot and the resource is offered",
			rows_of(conn) == 1 and "14:00" not in slots_on(week) and "10:00" in slots_on(week),
		)
		wait = (doc.next_refresh_at - datetime.now(UTC).replace(tzinfo=None)).total_seconds() / 60
		R.check(
			"x backoff: the next fetch is later than the plain cache time (5 min doubled, plus jitter)",
			9.0 <= wait <= 11.5,
			round(wait, 2),
		)
		frappe.db.set_value("Booking Calendar Connection", conn, "fail_policy", "Hide the resource")
		frappe.db.commit()
		R.check(
			"x policy 'hide': a feed that fails hides the resource (fail-closed)",
			slots_on(week) == [],
			slots_on(week),
		)
		srv.state["mode"] = "html"
		R.check(
			"x a web page instead of a calendar fails too (bad_type)", connections.refresh(conn) == "bad_type"
		)
		srv.state["mode"] = "ok"
		connections.refresh(conn)
		R.check(
			"x the feed works again: status Connected, resource back, error cleared",
			frappe.db.get_value("Booking Calendar Connection", conn, ["status", "error_count", "last_error"])
			== ("Connected", 0, "")
			and slots_on(week),
		)
		frappe.db.set_value(
			"Booking Calendar Connection", conn, "fail_policy", "Keep serving with the last data and warn"
		)
		frappe.db.commit()

		# a partial read is shown
		srv.state["feed"] = calendar(
			vevent("20270310T100000", "20270310T110000"),
			vevent("20270312T100000", "20270312T110000", "RRULE:FREQ=HOURLY;COUNT=4"),
		)
		connections.refresh(conn)
		doc = frappe.get_doc("Booking Calendar Connection", conn)
		R.check(
			"x an unsupported rule is skipped with a status (Needs attention, a count), never guessed",
			doc.status == "Needs attention" and "1" in (doc.last_error or ""),
			doc.last_error,
		)
		srv.state["feed"] = feed_day(week, 14)
		connections.refresh(conn)

		# the Desk button
		out = actions.test_connection(conn)
		R.check(
			"x 'Test connection' reports the numbers and stores nothing",
			out["ok"] and "1" in out["message"] and rows_of(conn) == 1 and SECRET not in json.dumps(out),
			out,
		)
		srv.state["mode"] = "500"
		out = actions.test_connection(conn)
		R.check(
			"x 'Test connection' of a failing feed gives a fixed text, no address",
			not out["ok"] and SECRET not in json.dumps(out) and "feed.test" not in json.dumps(out),
			out,
		)
		srv.state["mode"] = "ok"
		frappe.set_user("Guest")
		try:
			R.raises(
				"x 'Test connection' is for managers only",
				frappe.PermissionError,
				actions.test_connection,
				conn,
			)
		finally:
			frappe.set_user("Administrator")

		# the job
		set_settings(enabled=0)
		before = len(srv.log)
		frappe.db.set_value("Booking Calendar Connection", conn, "next_refresh_at", None)
		frappe.db.commit()
		R.check(
			"x refresh_calendars exits at once when the app is off (no fetch)",
			jobs.refresh_calendars() == 0 and len(srv.log) == before,
		)
		set_settings(enabled=1)
		R.check(
			"x refresh_calendars fetches a due connection",
			jobs.refresh_calendars() == 1 and len(srv.log) == before + 1,
		)
		R.check(
			"x ... and does not fetch it again before its time (cache TTL)",
			jobs.refresh_calendars() == 0 and len(srv.log) == before + 1,
		)
		next_at = frappe.db.get_value("Booking Calendar Connection", conn, "next_refresh_at")
		span = (next_at - datetime.now(UTC).replace(tzinfo=None)).total_seconds() / 60
		R.check(
			"x the next fetch is the cache time plus up to 10 percent jitter",
			4.5 <= span <= 5.6,
			round(span, 2),
		)
		others = [new_connection(f"x extra {i}", link=(i != 2)) for i in range(3)]
		disabled = new_connection("x disabled", link=True, status="Disabled")
		unused = new_connection("x orphan", link=False)
		frappe.db.sql(
			"update `tabBooking Calendar Connection` set next_refresh_at = null where name != %s", conn
		)
		frappe.db.commit()
		due = jobs.due_connections(datetime.now(UTC).replace(tzinfo=None))
		R.check(
			"x due: used enabled connections only (not Disabled, not an orphan)",
			sorted(due) == sorted(others[:2]),
			due,
		)
		queued = []
		real_enqueue, real_batch = frappe.enqueue, jobs.BATCH
		frappe.enqueue = lambda *a, **k: queued.append((a, k))
		jobs.BATCH = 1
		try:
			done = jobs.refresh_calendars()
		finally:
			frappe.enqueue, jobs.BATCH = real_enqueue, real_batch
		R.check(
			"x the batch limit: one connection per run and the next run is queued once",
			done == 1 and len(queued) == 1 and queued[0][1].get("job_id") == "foss_booking_refresh_calendars",
			(done, len(queued)),
		)
		jobs.refresh_calendars()
		R.check("x nothing left due: the job is one cheap query", jobs.refresh_calendars() == 0)
		del disabled, unused

		# an IDN host, and a failing name looks the same as a refused address
		idn = new_connection("x idn", link=False, url=f"https://пошта.укр/feed?key={SECRET}")
		srv.state["feed"] = feed_day(week, 14)
		R.check(
			"x an IDN feed address is saved and fetched by its punycode name: status Connected",
			connections.refresh(idn) is None
			and frappe.db.get_value("Booking Calendar Connection", idn, "status") == "Connected",
		)
		R.raises(
			"x a bad IDN address is refused when it is saved (a validation message, not a crash)",
			frappe.ValidationError,
			new_connection,
			"x badidn",
			link=False,
			url="https://a..b/feed",
		)
		nx = new_connection("x nx", link=False, url="https://nx.test/feed")
		priv = new_connection("x private", link=False, url="https://private.test/feed")
		texts = {}
		for key, name in (("nx", nx), ("private", priv)):
			connections.refresh(name)
			texts[key] = (
				frappe.db.get_value("Booking Calendar Connection", name, "last_error"),
				actions.test_connection(name)["message"],
			)
		R.check(
			"x a name that does not resolve and a name that resolves to a private address give the SAME status and the SAME Test connection text (no DNS probe)",
			texts["nx"] == texts["private"]
			and texts["nx"][0] == texts["nx"][1]
			and "could not be reached" in texts["nx"][0],
			texts,
		)

		# one worker at a time per connection
		import multiprocessing as mp

		ctx = mp.get_context("spawn")
		ready = ctx.Event()
		holder = ctx.Process(target=hold_connection_lock, args=(SITE_ARGS[0], SITE_ARGS[1], conn, 4, ready))
		holder.start()
		ready.wait(30)
		before = len(srv.log)
		R.check(
			"x a second worker finds the connection locked and fetches nothing",
			connections.refresh(conn) == "locked" and len(srv.log) == before,
		)
		holder.join(30)

		# the final re-check of book(): stale cache, live feed busy now
		frappe.db.set_value(
			"Booking Calendar Connection", conn, {"next_refresh_at": None, "last_attempt": None}
		)
		frappe.db.commit()
		connections.refresh(conn)  # the cache says: only 14:00 is busy
		frappe.db.set_value(
			"Booking Calendar Connection",
			conn,
			"last_attempt",
			datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1),
		)
		frappe.db.commit()
		srv.state["feed"] = feed_day(week, 14, 15)  # 15:00 is busy now, the cache does not know
		R.check("x stale cache: the slot at 15:00 is still offered", "15:00" in slots_on(week))
		fetches = len(srv.log)
		error = R.raises(
			"x book(): the final re-check sees the new busy event and refuses (SlotTaken)",
			SlotTaken,
			service.book,
			N["feed_event"],
			local_slot(week, 15),
			booker("x15"),
		)
		R.check(
			"x ... after ONE live fetch, and the cache now knows 15:00",
			len(srv.log) == fetches + 1 and "15:00" not in slots_on(week),
			(len(srv.log) - fetches, error),
		)
		# a feed that stalls: the policy decides; the wait is bounded by the short timeout
		srv.state["mode"] = "stall"
		frappe.db.set_value(
			"Booking Calendar Connection",
			conn,
			"last_attempt",
			datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1),
		)
		frappe.db.commit()
		started = time.monotonic()
		result = service.book(N["feed_event"], local_slot(week, 16), booker("x16"))
		elapsed = time.monotonic() - started
		R.check(
			"x book() with a stalled feed (keep serving): the booking is made on the last data after at most the short timeout",
			result["status"] == "Confirmed"
			and fetch_module.SHORT.read - 0.5 <= elapsed <= fetch_module.SHORT.total + 3,
			round(elapsed, 2),
		)
		R.check(
			"x ... and the connection shows the problem (Needs attention, timeout text)",
			frappe.db.get_value("Booking Calendar Connection", conn, "status") == "Needs attention",
		)
		R.check(
			"x ... no lock was held during the wait: the booking has its cells",
			frappe.db.count("Booking Slot Cell", {"booking": result["name"]}) == 6,
		)
		srv.state["mode"] = "ok"
		frappe.db.set_value(
			"Booking Calendar Connection",
			conn,
			{
				"fail_policy": "Hide the resource",
				"status": "Connected",
				"last_attempt": datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1),
			},
		)
		frappe.db.set_value(
			"Booking Calendar Connection", conn, "last_success", datetime.now(UTC).replace(tzinfo=None)
		)
		frappe.db.commit()
		srv.state["mode"] = "stall"
		R.raises(
			"x book() with a stalled feed (hide): the resource is not known to be free (SlotTaken)",
			SlotTaken,
			service.book,
			N["feed_event"],
			local_slot(week, 9),
			booker("x09"),
		)
		srv.state["mode"] = "ok"
		frappe.db.set_value(
			"Booking Calendar Connection",
			conn,
			{"status": "Connected", "last_attempt": datetime.now(UTC).replace(tzinfo=None)},
		)
		frappe.db.commit()
		fetches = len(srv.log)
		result = service.book(N["feed_event"], local_slot(week, 9), booker("x09b"))
		R.check(
			"x a fetch within 15 seconds of the last attempt is not repeated (minimum interval)",
			result["status"] == "Confirmed" and len(srv.log) == fetches,
		)
	finally:
		connections.fetcher = original
		srv.state["mode"] = "ok"
		frappe.set_user("Administrator")
		frappe.db.rollback()


def hold_connection_lock(site, sites_path, conn, seconds, ready):
	"""A second connection that holds the named lock of a connection for `seconds`."""
	connect(site, sites_path)
	frappe.db.sql("select get_lock(%s, 0)", (f"fbc:{conn}",))
	ready.set()
	time.sleep(seconds)
	frappe.db.sql("select release_lock(%s)", (f"fbc:{conn}",))
	frappe.destroy()


# --- the data rights: fixtures and helpers -----------------------------------------------------------------------

OWNER = "zz-owner-m3c@example.com"
PURGE_STATUS = ("Not Sent", "Sending")


class capture_enqueue:
	"""Record `frappe.enqueue` calls instead of queueing them (the jobs are called by hand)."""

	def __enter__(self):
		self.calls, self.real = [], frappe.enqueue
		frappe.enqueue = lambda *a, **k: self.calls.append((a, k))
		return self.calls

	def __exit__(self, *exc):
		frappe.enqueue = self.real


def priv_fixtures():
	if "priv_single" in N:
		return
	for key in ("priv_anna", "priv_boris"):
		N[key] = insert("Booking Resource", title=f"{PREFIX} {key}", schedule=N["week"], capacity=1).name
	N["priv_q"] = insert("Booking Question", label=f"{PREFIX} why", field_type="Data").name
	base = {
		"is_published": 1,
		"duration_minutes": 30,
		"slot_step_minutes": 30,
		"min_notice_minutes": 0,
		"horizon_days": 90,
		"cancel_cutoff_hours": 0,
		"reschedule_cutoff_hours": 0,
	}
	N["priv_single"] = insert(
		"Booking Offer",
		title=f"{PREFIX} priv single",
		resources=[{"resource": N["priv_anna"]}],
		questions=[{"question": N["priv_q"], "required": 0}],
		**base,
	).name
	N["priv_team"] = insert(
		"Booking Offer",
		title=f"{PREFIX} priv team",
		assignment="Collective",
		resources=[{"resource": N["priv_anna"]}, {"resource": N["priv_boris"]}],
		**base,
	).name
	frappe.db.commit()


def reset_counters():
	"""The per-address counters (24 h) of earlier runs and steps, and the IP counters of Frappe's limiter."""
	cache = frappe.cache()
	cache.delete_keys("foss_booking:data:*")
	cache.delete_keys("foss_booking:erase_alert:*")
	cache.delete_keys("*rl:foss_booking.privacy.api*")


def priv_settings(**extra):
	set_settings(
		**{
			"enabled": 1,
			"contact_email": OWNER,
			"default_language": "uk",
			"confirm_by_email": 0,
			"max_bookings_per_email_per_day": 0,
			"max_open_bookings_per_email": 0,
			"max_mails_per_recipient_per_day": 0,
			"data_mail_limit_per_day": 2,
			"create_lead": 1,
			"retention_months": 0,
			"retention_applies_to_paid": 0,
			"paid_bookings_retention": "Keep accounting documents, redact the booking",
			"event_mode_at_erasure": "Delete",
			"keep_by_law": 1,
			"mail_body_retention_days": 30,
			"public_route": "book",
			**extra,
		}
	)


def phone_of(tag):
	"""A phone number of its own per booker, so a scan for it finds this booker only."""
	import zlib

	return f"+3805{zlib.crc32(tag.encode()) % 10_000_000:07d}"


def email_of(tag):
	return f"{PREFIX.lower()}-{tag}@example.com"


def make_booking(tag, week, slot, event="priv_single", with_answer=True, **fields):
	"""A Confirmed booking of the booker `tag` in slot number `slot` of the week (7 half-hours a day from 09:00, five
	days); `fields` are written straight to the row."""
	weekday, hour = slot // 7, 9 + slot % 7
	from foss_booking.booking_core import service

	answers = (
		[{"question": N["priv_q"], "value": f"answer of {tag}"}]
		if with_answer and event == "priv_single"
		else None
	)
	result = service.book(
		N[event],
		local_slot(week, hour, weekday=weekday),
		{
			"name": f"{PREFIX} name {tag}",
			"email": email_of(tag),
			"phone": phone_of(tag),
			"notes": f"note of {tag}",
			"time_zone": KYIV,
			"language": "uk",
		},
		answers=answers,
	)
	if fields:
		frappe.db.set_value("Booking", result["name"], fields, update_modified=False)
		frappe.db.commit()
	return result["name"]


def age(name, days_ago, status="Completed", now=None):
	"""Make a booking that ended `days_ago` days before `now` (naive UTC), with the given status and no cells."""
	end = (now or datetime.now(UTC).replace(tzinfo=None)) - timedelta(days=days_ago)
	frappe.db.sql(
		"update `tabBooking` set start_utc = %s, end_utc = %s, blocked_start_utc = %s, blocked_end_utc = %s, status = %s where name = %s",
		(end - timedelta(minutes=30), end, end - timedelta(minutes=30), end, status, name),
	)
	frappe.db.sql("delete from `tabBooking Slot Cell` where booking = %s", name)
	frappe.db.commit()


def age_to(name, end, status="Completed"):
	frappe.db.sql(
		"update `tabBooking` set start_utc = %s, end_utc = %s, blocked_start_utc = %s, blocked_end_utc = %s, status = %s where name = %s",
		(end - timedelta(minutes=30), end, end - timedelta(minutes=30), end, status, name),
	)
	frappe.db.sql("delete from `tabBooking Slot Cell` where booking = %s", name)
	frappe.db.commit()


def decorate(booking, tag, mail_status=("Sent", "Not Sent")):
	"""Everything an erasure must reach, for one booking: mails (one per status), a Communication, a Comment, a Version, a
	Webhook Request Log row, a File."""
	email, name = email_of(tag), f"{PREFIX} name {tag}"
	for status in mail_status:
		row = frappe.sendmail(
			recipients=[email],
			subject=f"Hello {name}",
			message=f"Dear {name}",
			reference_doctype="Booking",
			reference_name=booking,
			now=False,
		)
		frappe.db.set_value("Email Queue", row.name, "status", status, update_modified=False)
	frappe.get_doc(
		{
			"doctype": "Communication",
			"communication_type": "Communication",
			"communication_medium": "Email",
			"sent_or_received": "Received",
			"subject": f"Re: {name}",
			"content": f"from {email}",
			"sender": email,
			"reference_doctype": "Booking",
			"reference_name": booking,
		}
	).insert(ignore_permissions=True)
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Comment",
			"reference_doctype": "Booking",
			"reference_name": booking,
			"content": f"called {name}",
		}
	).insert(ignore_permissions=True)
	frappe.get_doc(
		{
			"doctype": "Version",
			"ref_doctype": "Booking",
			"docname": booking,
			"data": json.dumps({"changed": [["booker_name", "x", name]]}),
		}
	).insert(ignore_permissions=True)
	frappe.get_doc(
		{
			"doctype": "Webhook Request Log",
			"reference_document": booking,
			"url": "https://hooks.example/x",
			"data": json.dumps({"booker": name, "email": email}),
			"response": name,
		}
	).insert(ignore_permissions=True, ignore_mandatory=True)
	frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{PREFIX} name {tag}.txt",
			"attached_to_doctype": "Booking",
			"attached_to_name": booking,
			"content": f"data of {name}",
			"is_private": 1,
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()


SCAN = {
	"Booking": ("booker_name", "booker_email", "booker_phone", "notes"),
	"Booking Answer": ("value",),
	"Version": ("data",),
	"Email Queue": ("message", "sender"),
	"Email Queue Recipient": ("recipient",),
	"Communication": ("subject", "content", "sender", "recipients"),
	"Comment": ("content",),
	"Webhook Request Log": ("data", "headers", "response"),
	"Event": ("subject", "description"),
	"Deleted Document": ("data",),
	"Lead": ("first_name", "email_id"),
	"Contact Email": ("email_id",),
	"File": ("file_name",),
	"Error Log": ("error", "method"),
}


class block_net:
	"""Any name lookup that is not the database, Redis or this machine is an outbound connection attempt (an exchange-rate
	lookup of ERPNext, for one): it fails the test and is counted."""

	LOCAL = ("localhost", "mariadb", "127.0.0.1", "::1")

	def __enter__(self):
		import socket

		self.real, self.blocked = socket.getaddrinfo, []

		def guarded(host, *args, **kwargs):
			if host in self.LOCAL or str(host).startswith("redis") or not host:
				return self.real(host, *args, **kwargs)
			self.blocked.append(str(host))
			raise OSError("outbound lookup blocked by the test")

		socket.getaddrinfo = guarded
		return self

	def __exit__(self, *exc):
		import socket

		socket.getaddrinfo = self.real


def scan_all(tag):
	"""`{table: rows}` of EVERY text column of the database that still holds the booker's name, e-mail or phone."""
	terms = (f"%{PREFIX} name {tag}%", f"%{email_of(tag)}%", f"%{phone_of(tag)}%")
	columns = {}
	for table, column in frappe.db.sql(
		"select table_name, column_name from information_schema.columns where table_schema = database() "
		"and data_type in ('char', 'varchar', 'tinytext', 'text', 'mediumtext', 'longtext', 'json')"
	):
		columns.setdefault(table, []).append(column)
	found = {}
	for table, names in columns.items():
		joined = "concat_ws(' ', " + ", ".join(f"`{c}`" for c in names) + ")"
		(count,) = frappe.db.sql(
			f"select count(*) from `{table}` where {joined} like %s or {joined} like %s or {joined} like %s",
			terms,
		)[0:1]
		if count[0]:
			found[table] = count[0]
	return found


def leftovers(tag):
	"""`{table: rows}` that still hold the booker's name or address."""
	name, email = f"%{PREFIX} name {tag}%", f"%{email_of(tag)}%"
	found = {}
	for table, columns in SCAN.items():
		clause = " or ".join(f"`{c}` like %(n)s or `{c}` like %(e)s" for c in columns)
		(rows,) = frappe.db.sql(f"select count(*) from `tab{table}` where {clause}", {"n": name, "e": email})[
			0:1
		]
		if rows[0]:
			found[table] = rows[0]
	return found


def mail_nonce(request):
	"""`(kind, nonce)` from the link in the mail of a request, read from the Email Queue."""
	import email
	import re
	from email import policy

	row = frappe.get_all(
		"Email Queue",
		filters={"reference_doctype": "Booking Data Request", "reference_name": request},
		fields=["message", "name"],
		order_by="creation desc",
		limit=1,
	)
	if not row:
		return None
	msg = email.message_from_string(row[0].message, policy=policy.SMTP)
	text = msg.get_body(("plain",)).get_content()
	match = re.search(r"/my-data/(download|erase)/(\S+)", text)
	return (match.group(1), match.group(2)) if match else None


def request_names(kind, **kw):
	from foss_booking.privacy import service

	with capture_enqueue() as calls:
		answer = service.record_request(kind, **kw)
	frappe.db.commit()
	return answer, [k.get("request_name") for _a, k in calls]


def flow(kind, tag, lang="uk"):
	"""Request, process (the job), return `(request, nonce or None)`."""
	from foss_booking.privacy import service

	_answer, names = request_names(kind, email=email_of(tag), lang=lang)
	request = names[0]
	service.process_data_request(request)
	frappe.db.commit()
	link = mail_nonce(request)
	return request, link[1] if link else None


def validation_text(call, *args, **kwargs):
	"""The text of the `ValidationError` a guest endpoint raises, or None when it did not raise."""
	try:
		call(*args, **kwargs)
	except frappe.ValidationError as error:
		return str(error)
	return None


# --- y: requests, links, export, rate limits -----------------------------------------------------------------------


def scenario_y():
	import frappe.handler

	from foss_booking.privacy import api, service

	priv_fixtures()
	priv_settings(data_mail_limit_per_day=0)
	reset_counters()
	a1 = make_booking("pa", 6, 0)
	a2 = make_booking("pa", 6, 1)
	team = make_booking("pa", 6, 2, event="priv_team")
	b1 = make_booking("pb", 6, 3)
	decorate(a1, "pa")
	since = frappe.utils.now()

	known, unknown = [], []
	answers_known, answers_unknown = set(), set()
	queue_before = frappe.db.count("Email Queue")
	for i in range(40):
		for kind_list, answers, address in (
			(known, answers_known, email_of("pa")),
			(unknown, answers_unknown, email_of(f"nobody{i}")),
		):
			started = time.perf_counter()
			answer, _ = request_names("Export", email=address, lang="uk")
			kind_list.append(time.perf_counter() - started)
			answers.add(json.dumps(answer, sort_keys=True))
	R.check(
		"y no enumeration: the answer is the same text for a known and an unknown address",
		answers_known == answers_unknown and len(answers_known) == 1,
		answers_known,
	)
	med_k, med_u = statistics.median(known), statistics.median(unknown)
	R.check(
		"y no enumeration: the work and its time are the same class (medians within 30 percent or 5 ms)",
		abs(med_k - med_u) <= max(0.3 * max(med_k, med_u), 0.005),
		(round(med_k * 1000, 2), round(med_u * 1000, 2)),
	)
	R.check("y the request itself mails nothing", frappe.db.count("Email Queue") == queue_before)
	rows = frappe.get_all(
		"Booking Data Request", filters={"creation": [">=", since]}, fields=["status", "email_hash", "kind"]
	)
	R.check(
		"y 80 requests recorded as Pending with only the salted hash of the address",
		len(rows) == 80 and all(r.status == "Pending" and len(r.email_hash) == 64 for r in rows),
		len(rows),
	)
	leaks = frappe.db.sql(
		"select count(*) from `tabBooking Data Request` where concat_ws(' ', email_hash, nonce_hash, public_id, token_hash) like %s",
		"%@example.com%",
	)[0][0]
	R.check("y no address is stored in a request row", leaks == 0)

	priv_settings(data_mail_limit_per_day=2)
	reset_counters()
	request, nonce = flow("Export", "pa")
	row = frappe.db.get_value(
		"Booking Data Request", request, ["status", "nonce_hash", "expires_at", "email_hash"], as_dict=True
	)
	R.check(
		"y a known address: the job mails ONE link, the request is Mailed with an expiry in one day",
		row.status == "Mailed" and nonce and len(row.nonce_hash) == 64 and row.nonce_hash != nonce,
		row,
	)
	hours = (row.expires_at - datetime.now(UTC).replace(tzinfo=None)).total_seconds() / 3600
	R.check("y the link expires in 24 hours", 23.5 <= hours <= 24.1, round(hours, 2))
	mail = frappe.get_all(
		"Email Queue",
		filters={"reference_doctype": "Booking Data Request", "reference_name": request},
		fields=["name"],
	)
	rec = frappe.get_all("Email Queue Recipient", filters={"parent": mail[0].name}, pluck="recipient")
	R.check(
		"y the mail goes to the address on the booking, once, and is tied to the request (not to a booking)",
		rec == [email_of("pa")] and len(mail) == 1,
		rec,
	)
	unknown_request, unknown_nonce = flow("Export", "nobodyzz")
	R.check(
		"y an unknown address: the job finds nothing, sends nothing, the request is Done",
		unknown_nonce is None
		and frappe.db.get_value("Booking Data Request", unknown_request, "status") == "Done"
		and not frappe.get_all("Email Queue", filters={"reference_name": unknown_request}),
	)

	# GET is safe
	for name in ("request_my_data", "request_erasure", "download_my_data", "confirm_erasure"):
		function = getattr(api, name)
		path = f"foss_booking.privacy.api.{name}"
		frappe.local.request = SimpleNamespace(method="GET")
		try:
			ok_get = True
			try:
				frappe.handler.is_valid_http_method(function)
			except frappe.PermissionError:
				ok_get = False
			frappe.local.request = SimpleNamespace(method="POST")
			frappe.handler.is_valid_http_method(function)
		finally:
			frappe.local.request = None
		R.check(
			f"y {name}: guest-callable, POST only, GET is refused",
			not ok_get
			and function in frappe.guest_methods
			# a list in Frappe 15, a tuple in Frappe 16
			and list(frappe.allowed_http_methods_for_whitelisted_func[function]) == ["POST"],
			(path, ok_get),
		)
	R.check(
		"y no page or route of the app changes anything on GET (the app has no www route yet)",
		not os.path.exists(os.path.join(os.path.dirname(api.__file__), "..", "www")),
	)

	# the link: same refusal for a wrong, unknown, empty, used and expired link
	wrong = validation_text(api.download_my_data, "x" * 43, "uk")
	R.check(
		"y a wrong token gets the neutral translated refusal",
		wrong is not None and "Це посилання більше не діє" in wrong,
		wrong,
	)
	R.check(
		"y wrong, empty and unknown tokens give the same text",
		validation_text(api.download_my_data, "", "uk") == wrong
		and validation_text(api.download_my_data, None, "uk") == wrong,
	)
	R.check(
		"y the erase endpoint cannot use an export link (the kind is part of the match)",
		validation_text(api.confirm_erasure, nonce, "uk") == wrong
		and frappe.db.get_value("Booking Data Request", request, "status") == "Mailed",
	)
	export = api.download_my_data(nonce, "uk")
	frappe.db.commit()
	text = json.dumps(export, ensure_ascii=False)
	ids = {b["id"] for b in export["bookings"]}
	R.check(
		"y the export holds exactly the requester's 3 bookings (the collective one too)",
		ids == {frappe.db.get_value("Booking", n, "public_id") for n in (a1, a2, team)},
		len(ids),
	)
	R.check(
		"y ... and nothing of another booker",
		email_of("pb") not in text
		and f"{PREFIX} name pb" not in text
		and frappe.db.get_value("Booking", b1, "public_id") not in text,
	)
	hashes = [frappe.db.get_value("Booking", n, ["token_hash", "booker_email_hash"]) for n in (a1, a2, team)]
	R.check(
		"y ... no token, no hash, no internal field, no link to another record",
		not any(h in text for pair in hashes for h in pair if h)
		and not any(k in text for k in ("token_hash", "erasure", "sales_", "created_contact", "email_hash")),
	)
	entry = next(
		b for b in export["bookings"] if b["id"] == frappe.db.get_value("Booking", team, "public_id")
	)
	R.check(
		"y the collective booking names the resources and nothing else about them",
		sorted(entry["resources"]) == sorted([f"{PREFIX} priv_anna", f"{PREFIX} priv_boris"])
		and entry["email"] == email_of("pa"),
		entry["resources"],
	)
	R.check(
		"y the export has the answers, the notes and the times",
		any(a["answer"] == "answer of pa" for b in export["bookings"] for a in b["answers"])
		and any(b["notes"] == "note of pa" for b in export["bookings"]),
	)
	row = frappe.db.get_value(
		"Booking Data Request", request, ["status", "email_hash", "used_at"], as_dict=True
	)
	R.check(
		"y the link is used up: the request is Done, the address hash cleared",
		row.status == "Done" and not row.email_hash and row.used_at,
	)
	R.check(
		"y a second POST of the used link is refused with the same text",
		validation_text(api.download_my_data, nonce, "uk") == wrong,
	)
	request2, nonce2 = flow("Export", "pa")
	frappe.db.set_value(
		"Booking Data Request",
		request2,
		"expires_at",
		datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1),
	)
	frappe.db.commit()
	R.check(
		"y an expired link is refused with the same text",
		validation_text(api.download_my_data, nonce2, "uk") == wrong,
	)
	R.check(
		"y the answers follow the language argument",
		"This link is no longer valid" in (validation_text(api.download_my_data, "x", "en") or "")
		and "ссылка больше не действует" in (validation_text(api.download_my_data, "x", "ru") or ""),
	)

	# the per-address limit counts every request, known or not, per kind
	priv_settings(data_mail_limit_per_day=2)
	reset_counters()
	counts = {}
	for who in ("pb", "ghost1"):
		for _i in range(3):
			request_names("Export", email=email_of(who))
		counts[who] = frappe.db.count(
			"Booking Data Request",
			{
				"creation": [">=", since],
				"kind": "Export",
				"email_hash": service._identity(email_of(who), None, None)[0],
			},
		)
	R.check(
		"y the limit (2 a day) is the same for a known and an unknown address: two recorded, the third is not",
		counts == {"pb": 2, "ghost1": 2},
		counts,
	)
	answer3, names3 = request_names("Export", email=email_of("pb"))
	R.check(
		"y ... and the over-limit answer is the same text with nothing queued",
		names3 == [] and "Якщо за цією адресою" in answer3["message"],
		answer3,
	)
	answer_erase, names_erase = request_names("Erase", email=email_of("pb"))
	R.check(
		"y the export limit does not use up the erase allowance (separate counters)", len(names_erase) == 1
	)
	# Frappe's own limiter per IP on the endpoints
	frappe.local.request = SimpleNamespace(method="POST")
	frappe.local.request_ip = "203.0.113.77"
	frappe.form_dict.cmd = "foss_booking.privacy.api.request_my_data"
	got = []
	try:
		with capture_enqueue():
			for i in range(12):
				try:
					api.request_my_data(email=email_of(f"iplimit{i}"), lang="uk")
					got.append("ok")
				except frappe.RateLimitExceededError:
					got.append("limited")
	finally:
		frappe.local.request = None
		reset_counters()
		frappe.db.rollback()
	R.check(
		"y the per-IP limit of Frappe's limiter: 10 pass, then 429",
		got[:10] == ["ok"] * 10 and got[10:] == ["limited", "limited"],
		got,
	)

	# a booking id with its token (the manage page) instead of an address
	from foss_booking.booking_core import service as booking_service

	frappe.db.rollback()
	priv_settings(data_mail_limit_per_day=0)
	reset_counters()
	made = booking_service.book(
		N["priv_single"],
		local_slot(6, 13),
		{"name": f"{PREFIX} name pt", "email": email_of("pt"), "language": "uk"},
	)
	frappe.db.commit()
	public_id = frappe.db.get_value("Booking", made["name"], "public_id")
	_ans, names = request_names("Erase", public_id=public_id, token=made["token"], lang="uk")
	service.process_data_request(names[0])
	frappe.db.commit()
	R.check(
		"y a booking id with its right token is resolved by the job and mailed",
		frappe.db.get_value("Booking Data Request", names[0], "status") == "Mailed"
		and mail_nonce(names[0]) is not None,
	)
	_ans, names = request_names("Erase", public_id=public_id, token="wrong-token", lang="uk")
	service.process_data_request(names[0])
	frappe.db.commit()
	R.check(
		"y the same id with a wrong token: the same answer, nothing mailed, Done",
		frappe.db.get_value("Booking Data Request", names[0], "status") == "Done"
		and mail_nonce(names[0]) is None
		and _ans == answer_erase,
	)
	R.check(
		"y an invalid address is a validation error, not an answer about existence",
		validation_text(api.request_my_data, "not-an-address", None, None, "uk") is not None
		and validation_text(api.request_my_data) is not None,
	)
	priv_settings(enabled=0)
	answer_off, names_off = request_names("Export", email=email_of("pa"), lang="uk")
	R.check(
		"y while the app is off: the same neutral answer and nothing recorded",
		names_off == [] and answer_off == answer_erase,
	)
	priv_settings()
	R.check(
		"y language fallback: an unknown language gives the default language",
		"Якщо за цією адресою" in request_names("Export", email=email_of("zz9"), lang="xx")[0]["message"],
	)
	R.check(
		"y English and Russian answers",
		"If this address has bookings"
		in request_names("Export", email=email_of("zz8"), lang="en")[0]["message"]
		and "Если по этому адресу" in request_names("Export", email=email_of("zz7"), lang="ru")[0]["message"],
	)


# --- z: erasure ----------------------------------------------------------------------------------------------------


def build_target(tag, week, first=0, paid=True):
	"""A booker's data in every place the erasure must reach: a past paid booking, a past free one (with its Event mirror),
	a future confirmed one, a future paid one and a future hold. Every booking is made by `service.book` with
	`create_lead` on, so the first one makes the Lead and the Contact (`created_lead`, `created_contact`) and the others
	link to them, as on a real site. Uses the slots `first` to `first + 4` of the week."""
	names = {}
	names["past_paid"] = make_booking(
		tag,
		week,
		first,
		payment_status="Paid" if paid else "None",
		price_snapshot=100,
		currency="UAH",
		payment_reference=f"PAY-{tag}",
		sales_invoice=f"SINV-ZZ-{tag}" if paid else None,
	)
	age(names["past_paid"], 100)
	names["past_free"] = make_booking(tag, week, first + 1)
	age(names["past_free"], 90)
	names["future"] = make_booking(tag, week, first + 2)
	names["future_paid"] = make_booking(
		tag, week, first + 3, payment_status="Paid" if paid else "None", price_snapshot=50, currency="UAH"
	)
	names["hold"] = make_booking(tag, week, first + 4)
	frappe.db.set_value(
		"Booking",
		names["hold"],
		{
			"status": "Pending confirmation",
			"hold_expires_at": datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
		},
		update_modified=False,
	)
	frappe.db.commit()
	for name in names.values():
		decorate(name, tag)
	return names


def erase_flow(tag):
	"""Request, process, confirm, and return `(request, nonce)` WITHOUT running the erasure job."""
	from foss_booking.privacy import api

	request, nonce = flow("Erase", tag)
	frappe.db.set_value(
		"Email Queue",
		{"reference_doctype": "Booking Data Request", "reference_name": request},
		"status",
		"Sent",
	)  # the link mail has gone
	frappe.db.commit()
	with capture_enqueue() as calls:
		answer = api.confirm_erasure(nonce, "uk")
	frappe.db.commit()
	return request, nonce, answer, calls


def send_all(names):
	"""The mail flush of a real site, by hand: every queued mail of these bookings is now Sent."""
	frappe.db.sql(
		"update `tabEmail Queue` set status = 'Sent' where reference_doctype = 'Booking' and reference_name in %s",
		(tuple(names.values()),),
	)
	frappe.db.commit()


def calendar_methods(address):
	"""The ICS METHODs of the queued mails to an address."""
	import email
	from email import policy

	methods = []
	for (message,) in frappe.db.sql(
		"select eq.message from `tabEmail Queue` eq join `tabEmail Queue Recipient` r on r.parent = eq.name where r.recipient = %s",
		address,
	):
		msg = email.message_from_string(message, policy=policy.SMTP)
		for part in msg.walk():
			if part.get_content_type() == "text/calendar":
				methods += [
					line[7:] for line in part.get_content().splitlines() if line.startswith("METHOD:")
				]
	return methods


def snapshot(tags):
	"""Counts per table and the redactable columns of the bookings of the tags: what a second run must not change."""
	tables = {
		t: frappe.db.count(t)
		for t in (
			"Booking",
			"Booking Answer",
			"Email Queue",
			"Email Queue Recipient",
			"Communication",
			"Comment",
			"Version",
			"Webhook Request Log",
			"Event",
			"Lead",
			"ToDo",
			"File",
			"Deleted Document",
		)
	}
	rows = frappe.db.sql(
		"select name, status, booker_name, booker_email, notes, erasure_status, price_snapshot, payment_status from `tabBooking` where booker_email_hash != '' or erasure_status != 'None' order by name"
	)
	return tables, rows


def scenario_z():
	from foss_booking.privacy import api, erasure

	priv_fixtures()
	priv_settings(data_mail_limit_per_day=0)
	reset_counters()
	since = frappe.utils.now()
	target = build_target("erasetarget", 7)
	other = build_target("eraseother", 7, first=5)
	other_before = snapshot_of(other)
	before = leftovers("erasetarget")
	R.check(
		"z fixture: the booker's data is in every table the erasure must reach",
		{
			"Booking",
			"Version",
			"Email Queue",
			"Email Queue Recipient",
			"Communication",
			"Comment",
			"Webhook Request Log",
			"Event",
			"Lead",
			"File",
		}
		<= set(before),
		sorted(before),
	)
	cells_before = {n: frappe.db.count("Booking Slot Cell", {"booking": n}) for n in target.values()}
	request, nonce, answer, calls = erase_flow("erasetarget")
	R.check(
		"z confirm_erasure: one-time, queues ONE erase job, answers with the neutral accepted text",
		len(calls) == 1 and calls[0][1]["request_name"] == request and "Запит прийнято" in answer["message"],
		(len(calls), answer),
	)
	R.check(
		"z a second POST of the confirm link is refused (used) and queues nothing",
		validation_text(api.confirm_erasure, nonce, "uk") is not None,
	)
	R.check(
		"z GET-like re-use: the booker's data is still there before the job runs",
		frappe.db.get_value("Booking", target["past_free"], "booker_email") == email_of("erasetarget"),
	)
	count = erasure.erase_booker(request)
	R.check("z erase_booker redacted the 5 bookings", count == 5, count)
	frappe.db.commit()
	left = leftovers("erasetarget")
	R.check(
		"z only the still queued (not sent) cancellation mails of the future bookings keep the booker's data",
		set(left) <= {"Email Queue", "Email Queue Recipient"} and left.get("Email Queue", 0) >= 1,
		left,
	)
	for name in ("past_paid", "past_free", "future", "future_paid", "hold"):
		row = frappe.db.get_value(
			"Booking",
			target[name],
			[
				"booker_name",
				"booker_email",
				"booker_phone",
				"notes",
				"token_hash",
				"booker_email_hash",
				"contact",
				"lead",
				"erasure_status",
				"erasure_request",
			],
			as_dict=True,
		)
		R.check(
			f"z booking {name}: name, e-mail, phone, notes, token hash, email hash and links are gone",
			row.booker_name == "[erased]"
			and not (
				row.booker_email
				or row.booker_phone
				or row.notes
				or row.token_hash
				or row.booker_email_hash
				or row.lead
				or row.contact
			)
			and row.erasure_status == "Erased"
			and not row.erasure_request,
			row,
		)
	sent_left = frappe.db.count(
		"Email Queue",
		{"reference_doctype": "Booking", "reference_name": ["in", list(target.values())], "status": "Sent"},
	)
	R.check(
		"z the mails that were already sent are deleted at once (Email Queue, Sent: 0 left)",
		sent_left == 0,
		sent_left,
	)
	R.check(
		"z the answers of the bookings are blank",
		frappe.db.count("Booking Answer", {"parent": ["in", list(target.values())], "value": ["!=", ""]})
		== 0,
	)
	paid = frappe.db.get_value(
		"Booking",
		target["past_paid"],
		[
			"price_snapshot",
			"currency",
			"payment_status",
			"payment_reference",
			"sales_invoice",
			"status",
			"end_utc",
		],
		as_dict=True,
	)
	R.check(
		"z a paid booking keeps its accounting data (price, currency, status, reference, invoice link, times)",
		paid.price_snapshot == 100
		and paid.currency == "UAH"
		and paid.payment_status == "Paid"
		and paid.payment_reference == "PAY-erasetarget"
		and paid.sales_invoice == "SINV-ZZ-erasetarget"
		and paid.status == "Completed",
		paid,
	)
	R.check(
		"z future bookings are cancelled first, their cells released",
		all(
			frappe.db.get_value("Booking", target[n], "status") == "Cancelled"
			and frappe.db.count("Booking Slot Cell", {"booking": target[n]}) == 0
			for n in ("future", "future_paid", "hold")
		)
		and cells_before[target["future"]] > 0,
		cells_before,
	)
	R.check(
		"z the past bookings keep their status",
		frappe.db.get_value("Booking", target["past_free"], "status") == "Completed",
	)
	todos = frappe.get_all(
		"ToDo",
		filters={"reference_type": "Booking", "reference_name": ["in", list(target.values())]},
		fields=["reference_name", "description"],
	)
	R.check(
		"z a paid future booking gets a refund ToDo (no personal data in it)",
		[t.reference_name for t in todos] == [target["future_paid"]]
		and "erasetarget" not in todos[0].description,
		todos,
	)
	R.check(
		"z the cancellation of the confirmed future booking was mailed to the booker BEFORE the redaction (a CANCEL file is queued)",
		"CANCEL" in calendar_methods(email_of("erasetarget")),
		calendar_methods(email_of("erasetarget")),
	)
	R.check(
		"z the Event mirrors (a past booking's by the erasure, a future one's by the cancel) are gone in mode Delete",
		not frappe.db.exists(
			"Event", {"reference_doctype": "Booking", "reference_docname": ["in", list(target.values())]}
		)
		and "Event" not in left,
	)
	R.check(
		"z the Lead this app made is deleted, with no copy in Deleted Document",
		not frappe.db.exists("Lead", {"email_id": email_of("erasetarget")})
		and "Lead" not in leftovers("erasetarget")
		and "Deleted Document" not in leftovers("erasetarget"),
	)
	req = frappe.db.get_value(
		"Booking Data Request", request, ["status", "email_hash", "public_id", "token_hash"], as_dict=True
	)
	R.check(
		"z the request is Done and holds no hash of the address",
		req.status == "Done" and not req.email_hash and not req.public_id and not req.token_hash,
		req,
	)
	R.check(
		"z another booker's rows are untouched (every table, every field)",
		snapshot_of(other) == other_before and leftovers("eraseother") != {},
		leftovers("eraseother").keys(),
	)
	snap = snapshot(["erasetarget"])
	R.check(
		"z a second run changes nothing (the job and the steps are idempotent)",
		erasure.erase_booker(request) == 0
		and erasure.erase_bookings(list(target.values()), request) == 0
		and snapshot(["erasetarget"]) == snap,
	)

	# the queued mails go once they are sent, then `purge_old_data` removes the rest
	from foss_booking.privacy import jobs

	sent = frappe.db.sql_list(
		"select eq.name from `tabEmail Queue` eq join `tabEmail Queue Recipient` r on r.parent = eq.name where r.recipient = %s",
		email_of("erasetarget"),
	)
	R.check(
		"z the cancellation mail is still waiting to be sent (not deleted by the erasure)",
		len(sent) >= 1,
		len(sent),
	)
	send_all(target)
	counts = jobs.purge_old_data()
	R.check(
		"z purge_old_data removes the mails of erased bookings once sent: nothing of the booker is left anywhere",
		counts["mails"] >= 1 and leftovers("erasetarget") == {},
		(counts, leftovers("erasetarget")),
	)
	R.check(
		"z a scan of EVERY text column of the database finds nothing of the booker's name, e-mail or phone",
		scan_all("erasetarget") == {},
		scan_all("erasetarget"),
	)
	lead_rows = frappe.db.count("Lead", {"email_id": email_of("erasetarget")}) + frappe.db.count(
		"Contact Email", {"email_id": email_of("erasetarget")}
	)
	R.check("z the Lead and the Contact the app made are gone", lead_rows == 0, lead_rows)

	# a crash after a step: the end state equals an uninterrupted run
	for number, point in enumerate(("_redact_event", "_delete_docs", "_redact_payment", "_delete_mail")):
		tag = f"crash{point.strip('_')}"
		names = build_target(tag, 8, first=5 * number, paid=False)
		crash_request, _n, _a, _c = erase_flow(tag)
		real = getattr(erasure, point)
		state = {"raised": 0}

		def failing(*args, _real=real, _state=state, **kwargs):
			if not _state["raised"]:
				_state["raised"] = 1
				raise RuntimeError("injected")
			return _real(*args, **kwargs)

		setattr(erasure, point, failing)
		try:
			first = erasure.erase_booker(crash_request)
		finally:
			setattr(erasure, point, real)
		status = frappe.db.get_value("Booking Data Request", crash_request, "status")
		half = frappe.db.get_value("Booking", names["past_free"], "booker_email")
		R.check(
			f"z crash in {point}: the request is Failed and no booking is left with a cleared address and unredacted rows",
			first == 0 and status == "Failed" and half == email_of(tag),
			(first, status),
		)
		again = erasure.erase_booker(crash_request)
		frappe.db.commit()
		send_all(names)
		jobs.purge_old_data()
		R.check(
			f"z crash in {point}: the re-run ends in the same clean state as an uninterrupted run",
			again == 5
			and leftovers(tag) == {}
			and frappe.db.get_value("Booking Data Request", crash_request, "status") == "Done"
			and all(frappe.db.get_value("Booking", n, "erasure_status") == "Erased" for n in names.values()),
			(again, leftovers(tag)),
		)

	# the owner's choices
	priv_settings(event_mode_at_erasure="Anonymise")
	tag = "eraseanon"
	names = build_target(tag, 9)
	request, _n, _a, _c = erase_flow(tag)
	erasure.erase_booker(request)
	event = frappe.db.get_value(
		"Event", {"reference_doctype": "Booking", "reference_docname": names["past_free"]}
	)
	R.check(
		"z event_mode_at_erasure = Anonymise: the Event of a past booking stays, without the booker's name",
		event is not None
		and "Event" not in leftovers(tag)
		and frappe.db.get_value("Event", event, "description") in ("", None),
		(event, sorted(leftovers(tag))),
	)
	priv_settings(paid_bookings_retention="Do not erase paid bookings at all")
	tag = "erasekeep"
	names = build_target(tag, 10)
	request, _n, _a, _c = erase_flow(tag)
	erasure.erase_booker(request)
	R.check(
		"z paid_bookings_retention = do not erase: the paid bookings are left whole, the free ones are erased",
		frappe.db.get_value("Booking", names["past_paid"], "booker_email") == email_of(tag)
		and frappe.db.get_value("Booking", names["past_paid"], "erasure_status") == "None"
		and frappe.db.get_value("Booking", names["past_free"], "booker_name") == "[erased]",
	)
	priv_settings()
	del since


def snapshot_of(names):
	rows = frappe.db.sql(
		"select name, status, booker_name, booker_email, booker_phone, notes, token_hash, erasure_status, price_snapshot, payment_status from `tabBooking` where name in %s order by name",
		(tuple(names.values()),),
	)
	deps = {
		t: frappe.db.count(t, {"reference_name": ["in", list(names.values())]})
		for t in ("Communication", "Comment", "Email Queue")
	}
	versions = frappe.db.count("Version", {"docname": ["in", list(names.values())]})
	hooks = frappe.db.count("Webhook Request Log", {"reference_document": ["in", list(names.values())]})
	return rows, deps, versions, hooks


# --- concurrency: two confirms, two jobs ---------------------------------------------------------------------------


def confirm_worker(index, site, sites_path, barrier, nonce, queue):
	connect(site, sites_path)
	frappe.set_user("Guest")
	frappe.enqueue = lambda *a, **k: None
	from foss_booking.privacy import service

	barrier.wait(timeout=60)
	try:
		service.confirm_erasure(nonce, "uk")
		frappe.db.commit()
		queue.put((index, "ok"))
	except frappe.ValidationError:
		frappe.db.rollback()
		queue.put((index, "refused"))
	except Exception as error:  # noqa: BLE001
		queue.put((index, repr(error)[:200]))
	frappe.destroy()


def erase_worker(index, site, sites_path, barrier, request, queue):
	connect(site, sites_path)
	from foss_booking.privacy import erasure

	barrier.wait(timeout=60)
	try:
		queue.put((index, erasure.erase_booker(request)))
	except Exception as error:  # noqa: BLE001
		queue.put((index, repr(error)[:200]))
	frappe.destroy()


def run_pair(target, *args):
	ctx = multiprocessing.get_context("spawn")
	barrier, queue = ctx.Barrier(2), ctx.Queue()
	processes = [
		ctx.Process(target=target, args=(i, SITE_ARGS[0], SITE_ARGS[1], barrier, *args, queue))
		for i in range(2)
	]
	for process in processes:
		process.start()
	results = sorted(queue.get(timeout=120) for _ in processes)
	for process in processes:
		process.join(timeout=60)
	frappe.db.rollback()
	return results


def scenario_zc():
	from foss_booking.privacy import erasure

	priv_fixtures()
	priv_settings(data_mail_limit_per_day=0)
	reset_counters()
	tag = "eraseconc"
	names = build_target(tag, 11)
	request, nonce = flow("Erase", tag)
	frappe.db.set_value(
		"Email Queue",
		{"reference_doctype": "Booking Data Request", "reference_name": request},
		"status",
		"Sent",
	)
	frappe.db.commit()
	results = run_pair(confirm_worker, nonce)
	outcomes = sorted(r[1] for r in results)
	R.check(
		"zc two confirms of the same link at the same moment: exactly one wins, the other is refused",
		outcomes == ["ok", "refused"],
		results,
	)
	R.check(
		"zc the request is Used once",
		frappe.db.get_value("Booking Data Request", request, "status") == "Used",
	)
	results = run_pair(erase_worker, request)
	frappe.db.commit()
	R.check(
		"zc two erasure jobs at the same moment: no error, one does the work (5 bookings), the other finds the request taken or done (0)",
		sorted(r[1] for r in results) == [0, 5],
		results,
	)
	R.check(
		"zc ... the end state is clean and the request Done",
		frappe.db.get_value("Booking Data Request", request, "status") == "Done"
		and all(frappe.db.get_value("Booking", n, "erasure_status") == "Erased" for n in names.values()),
	)
	left = leftovers(tag)
	R.check(
		"zc ... with nothing left but the queued cancellation mails",
		set(left) <= {"Email Queue", "Email Queue Recipient"},
		left,
	)
	del erasure


# --- zd: the Lead and the Contact of the app, staff notes, the on/off oracle, the text check ----------------------------


def guarded(function):
	"""Run a scenario with every outbound name lookup blocked; the scenario fails if one was attempted."""

	def run():
		with block_net() as net:
			function()
		R.check(
			f"{function.__name__}: no outbound lookup was attempted (no exchange rate, no DNS)",
			not net.blocked,
			net.blocked,
		)

	run.__name__ = function.__name__
	return run


def erase_and_sweep(tag, names):
	"""The whole guest flow for a booker, the mail flush by hand and the purge job; returns the redacted count."""
	from foss_booking.privacy import erasure, jobs

	request, _nonce, _answer, _calls = erase_flow(tag)
	count = erasure.erase_booker(request)
	frappe.db.commit()
	send_all(names)
	jobs.purge_old_data()
	return request, count


def lead_state(tag):
	return {
		"leads": frappe.db.count("Lead", {"email_id": email_of(tag)}),
		"contacts": frappe.db.count("Contact Email", {"email_id": email_of(tag)}),
	}


def scenario_zd():
	from foss_booking.booking_core import service
	from foss_booking.privacy import api, jobs

	priv_fixtures()
	priv_settings(data_mail_limit_per_day=0)
	reset_counters()
	week = 2

	one = {"b": make_booking("leadone", week, 0)}
	row = frappe.db.get_value(
		"Booking", one["b"], ["lead", "contact", "created_lead", "created_contact"], as_dict=True
	)
	R.check(
		"zd fixture: service.book with create_lead made a Lead and a Contact and linked both",
		row.lead and row.contact and row.created_lead and row.created_contact,
		row,
	)
	request, count = erase_and_sweep("leadone", one)
	R.check(
		"zd ONE booking whose Lead and Contact the app made: the erasure ends Done (no LinkExistsError)",
		count == 1
		and frappe.db.get_value("Booking Data Request", request, "status") == "Done"
		and frappe.db.get_value("Booking", one["b"], "erasure_status") == "Erased",
		count,
	)
	R.check(
		"zd ... the Lead and the Contact are gone, the booking links to nothing, nothing of the booker is left in any column",
		lead_state("leadone") == {"leads": 0, "contacts": 0}
		and not frappe.db.get_value("Booking", one["b"], "lead")
		and scan_all("leadone") == {},
		(lead_state("leadone"), scan_all("leadone")),
	)

	two = {"a": make_booking("leadtwo", week, 1), "b": make_booking("leadtwo", week, 2)}
	request, count = erase_and_sweep("leadtwo", two)
	R.check(
		"zd TWO bookings of one booker (one Lead, linked by both): both erased, the Lead gone",
		count == 2 and lead_state("leadtwo") == {"leads": 0, "contacts": 0} and scan_all("leadtwo") == {},
		(count, lead_state("leadtwo")),
	)

	moved = {"b": make_booking("leadmove", week, 3)}
	service.reschedule_booking(moved["b"], local_slot(week, 15, weekday=3), by="Staff")
	request, count = erase_and_sweep("leadmove", moved)
	R.check(
		"zd a booking AFTER a reschedule: the erasure works the same",
		count == 1 and lead_state("leadmove") == {"leads": 0, "contacts": 0} and scan_all("leadmove") == {},
		(count, lead_state("leadmove")),
	)

	old = {"b": make_booking("leadold", week, 4)}
	age(old["b"], 400)
	priv_settings(retention_months=6, data_mail_limit_per_day=0)
	counts = jobs.purge_old_data()
	frappe.db.commit()
	send_all(old)
	jobs.purge_old_data()
	R.check(
		"zd purge_old_data of an aged booking with a Lead of the app: erased, Lead and Contact gone, nothing left",
		counts["erased"] >= 1
		and frappe.db.get_value("Booking", old["b"], "erasure_status") == "Erased"
		and lead_state("leadold") == {"leads": 0, "contacts": 0}
		and scan_all("leadold") == {},
		(counts, lead_state("leadold"), scan_all("leadold")),
	)
	priv_settings(data_mail_limit_per_day=0)

	priv_settings(paid_bookings_retention="Do not erase paid bookings at all", data_mail_limit_per_day=0)
	kept = {
		"paid": make_booking("leadkeep", week, 5, payment_status="Paid", price_snapshot=10, currency="UAH"),
		"free": make_booking("leadkeep", week, 6),
	}
	request, count = erase_and_sweep("leadkeep", kept)
	paid_row = frappe.db.get_value(
		"Booking", kept["paid"], ["lead", "erasure_status", "booker_email"], as_dict=True
	)
	R.check(
		"zd a paid booking kept whole still links the Lead: the Lead is KEPT, the free booking is erased, the request is Done",
		count == 1
		and lead_state("leadkeep")["leads"] == 1
		and paid_row.lead
		and paid_row.erasure_status == "None"
		and paid_row.booker_email == email_of("leadkeep")
		and frappe.db.get_value("Booking Data Request", request, "status") == "Done"
		and not frappe.db.get_value("Booking", kept["free"], "lead"),
		(count, lead_state("leadkeep"), paid_row),
	)
	priv_settings(data_mail_limit_per_day=0)

	# staff notes: never exported, erased; a resource writes them, not the booker's note
	note = {"b": make_booking("staffnote", week, 7)}
	frappe.db.set_value(
		"Booking", note["b"], {"staff_notes": "INTERNAL-REMARK-77", "notes": "booker said hello"}
	)
	frappe.db.commit()
	request, nonce = flow("Export", "staffnote")
	export = api.download_my_data(nonce, "uk")
	frappe.db.commit()
	text = json.dumps(export, ensure_ascii=False)
	R.check(
		"zd the export holds the booker's note and NEVER the staff notes",
		"booker said hello" in text and "INTERNAL-REMARK-77" not in text and "staff_notes" not in text,
		text[:200],
	)
	spec_email = f"{PREFIX.lower()}-spec-m3c@example.com"
	insert(
		"User",
		email=spec_email,
		first_name=f"{PREFIX} spec",
		send_welcome_email=0,
		roles=[{"role": "Booking Resource"}],
	)
	frappe.db.set_value("Booking Resource", N["priv_anna"], "user", spec_email)
	frappe.db.commit()
	frappe.set_user(spec_email)
	try:
		doc = frappe.get_doc("Booking", note["b"])
		doc.staff_notes, doc.notes = "written by the resource", "tampered booker note"
		doc.save()
	finally:
		frappe.set_user("Administrator")
		frappe.db.set_value("Booking Resource", N["priv_anna"], "user", None)
		frappe.db.commit()
	after = frappe.db.get_value("Booking", note["b"], ["staff_notes", "notes"], as_dict=True)
	R.check(
		"zd a Booking Resource can write staff_notes but not the booker's note (permlevel 1)",
		after.staff_notes == "written by the resource" and after.notes == "booker said hello",
		after,
	)
	request, count = erase_and_sweep("staffnote", note)
	R.check(
		"zd the erasure clears both notes",
		frappe.db.get_value("Booking", note["b"], ["staff_notes", "notes"]) == ("", ""),
		count,
	)

	# no on/off oracle, and the text check of the data mails
	priv_settings(enabled=0)
	off = validation_text(api.request_my_data, "not-an-address", None, None, "uk")
	priv_settings(enabled=1)
	on = validation_text(api.request_my_data, "not-an-address", None, None, "uk")
	R.check(
		"zd an invalid address gives the same error whether the app is on or off (no on/off oracle)",
		off is not None and off == on,
		(off, on),
	)
	# an owner's edited data mail text that lost the one-time link: the shipped text is sent instead
	import email as email_lib
	from email import policy as email_policy

	from foss_booking.notify import send

	name = "Booking: export_link (uk)"
	template = frappe.get_doc("Email Template", name)
	kept = (template.subject, template.response_html)
	template.subject, template.response_html = "ZZ no link", "<p>Hello, no link here</p>"
	template.save(ignore_permissions=True)
	frappe.db.commit()
	try:
		queued = send.send_data_link(
			"ZZ-ZD-REQ", f"{PREFIX.lower()}-zd@example.com", "export_link", "A", "zdnonce", "uk"
		)
		row = frappe.get_doc("Email Queue", queued)
		body = (
			email_lib.message_from_string(row.message, policy=email_policy.SMTP)
			.get_body(("html",))
			.get_content()
		)
		R.check(
			"zd a data mail text without {{ data_link }} is replaced by the shipped one: the link is in the mail",
			"my-data/download/zdnonce" in body and "Hello, no link here" not in body,
		)
		frappe.db.delete("Email Queue Recipient", {"parent": queued})
		frappe.db.delete("Email Queue", {"name": queued})
	finally:
		template = frappe.get_doc("Email Template", name)
		template.subject, template.response_html = kept
		template.save(ignore_permissions=True)
		frappe.db.commit()
	frappe.local.lang = "en"


# --- za: the retention job ---------------------------------------------------------------------------------------


def scenario_za():
	from foss_booking.privacy import jobs, logic

	priv_fixtures()
	priv_settings(retention_months=6, data_mail_limit_per_day=0)
	now = datetime.now(UTC).replace(
		microsecond=0
	)  # the job's cutoff and the test's are then the same to the second
	db_now = now.replace(tzinfo=None)
	cutoff = logic.retention_cutoff(db_now, 6)
	cases = {
		"old": (cutoff - timedelta(days=1), True),
		"just_before": (cutoff - timedelta(seconds=1), True),
		"at_cutoff": (cutoff, False),
		"just_after": (cutoff + timedelta(seconds=1), False),
		"after": (cutoff + timedelta(days=1), False),
		"recent": (db_now - timedelta(days=5), False),
	}
	booked = {}
	for i, (key, (end, _erased)) in enumerate(cases.items()):
		booked[key] = make_booking(f"ret{key}", 4, i)
		age_to(booked[key], end)
	paid = make_booking("retpaid", 4, 6, payment_status="Paid", price_snapshot=10, currency="UAH")
	age_to(paid, cutoff - timedelta(days=30))
	future = make_booking("retfuture", 4, 7)
	set_settings(retention_months=6)
	before_queue = frappe.db.count("Email Queue")
	counts = jobs.purge_old_data(now)
	erased = {k: frappe.db.get_value("Booking", booked[k], "erasure_status") == "Erased" for k in cases}
	R.check(
		"za retention 6 months: exactly the bookings that ended BEFORE the cutoff are erased (to the second)",
		erased == {k: v[1] for k, v in cases.items()},
		erased,
	)
	R.check(
		"za a paid booking is kept by default (retention_applies_to_paid is off)",
		frappe.db.get_value("Booking", paid, "erasure_status") == "None",
	)
	R.check(
		"za a future booking is never touched",
		frappe.db.get_value("Booking", future, "erasure_status") == "None"
		and frappe.db.get_value("Booking", future, "status") == "Confirmed",
	)
	R.check(
		"za the retention erased bookings keep their times and status, and the booker data is gone",
		frappe.db.get_value("Booking", booked["old"], ["booker_email", "booker_name", "status"])
		== ("", "[erased]", "Completed")
		and counts["erased"] == 2,
		counts,
	)
	priv_settings(retention_months=6, retention_applies_to_paid=1)
	jobs.purge_old_data(now)
	R.check(
		"za with retention_applies_to_paid the paid booking goes too (accounting data kept)",
		frappe.db.get_value("Booking", paid, ["erasure_status", "price_snapshot", "payment_status"])
		== ("Erased", 10, "Paid"),
	)
	paid2 = make_booking("retpaid2", 4, 8, payment_status="Paid", price_snapshot=10, currency="UAH")
	age_to(paid2, cutoff - timedelta(days=30))
	priv_settings(
		retention_months=6,
		retention_applies_to_paid=1,
		paid_bookings_retention="Do not erase paid bookings at all",
	)
	jobs.purge_old_data(now)
	R.check(
		"za 'do not erase paid bookings' wins over retention_applies_to_paid",
		frappe.db.get_value("Booking", paid2, "erasure_status") == "None",
	)
	priv_settings(retention_months=0)
	late = make_booking("retlate", 4, 9)
	age_to(late, db_now - timedelta(days=3000))
	R.check(
		"za retention_months = 0 keeps everything (and the job does nothing)",
		jobs.purge_old_data(now)["erased"] == 0
		and frappe.db.get_value("Booking", late, "erasure_status") == "None",
	)
	priv_settings(retention_months=6, enabled=0)
	R.check(
		"za the job exits at once when the app is off",
		jobs.purge_old_data(now) == {} and frappe.db.get_value("Booking", late, "erasure_status") == "None",
	)
	priv_settings(retention_months=6)
	real = jobs.BATCH
	jobs.BATCH = 1
	extra = [make_booking(f"retb{i}", 4, 10 + i) for i in range(3)]
	for name in extra:
		age_to(name, cutoff - timedelta(days=2))
	queued = []
	real_enqueue = frappe.enqueue
	frappe.enqueue = lambda *a, **k: queued.append(k)
	try:
		jobs.purge_old_data(now)
	finally:
		jobs.BATCH, frappe.enqueue = real, real_enqueue
	R.check(
		"za the batch limit: one booking per run (plus the leftovers), the next run is queued",
		sum(frappe.db.get_value("Booking", n, "erasure_status") == "Erased" for n in extra + [late]) >= 1
		and sum(k.get("job_id") == "foss_booking_purge_old_data" for k in queued) == 1,
		queued,
	)
	frappe.db.sql("update `tabBooking` set erasure_status = 'None' where name = %s", late)
	frappe.db.commit()

	# data requests: expire the unused link, delete the rows 7 days after expiry, with their mails
	priv_settings(retention_months=0)
	rows = {}
	for key, delta in (
		("fresh", timedelta(hours=-1)),
		("expired_recent", timedelta(hours=2)),
		("old", timedelta(days=8)),
		("six_days", timedelta(days=6)),
	):
		doc = insert(
			"Booking Data Request",
			kind="Export",
			status="Mailed",
			email_hash="a" * 64,
			nonce_hash=f"{key:x<64}"[:64],
			expires_at=db_now - delta,
		)
		rows[key] = doc.name
		frappe.get_doc(
			{
				"doctype": "Email Queue",
				"sender": OWNER,
				"message": "x",
				"reference_doctype": "Booking Data Request",
				"reference_name": doc.name,
				"status": "Sent",
			}
		).insert(ignore_permissions=True)
	frappe.db.commit()
	jobs.purge_old_data(now)
	states = {
		k: frappe.db.get_value("Booking Data Request", n, ["status", "email_hash"]) for k, n in rows.items()
	}
	R.check(
		"za an unused link that expired is marked Expired with its hash cleared; one that is still valid is left",
		states["expired_recent"] == ("Expired", "") and states["fresh"] == ("Mailed", "a" * 64),
		states,
	)
	R.check(
		"za request rows go seven days after their link expired (8 days: gone with its mail; 6 days: kept)",
		not frappe.db.exists("Booking Data Request", rows["old"])
		and not frappe.db.exists("Email Queue", {"reference_name": rows["old"]})
		and frappe.db.exists("Booking Data Request", rows["six_days"]),
	)
	# the Webhook Request Log
	logs = {}
	for key, days in (("old", 40), ("new", 5)):
		doc = frappe.get_doc(
			{
				"doctype": "Webhook Request Log",
				"reference_document": booked["recent"],
				"url": "https://x.example",
				"data": f"{key}",
			}
		).insert(ignore_permissions=True, ignore_mandatory=True)
		frappe.db.set_value(
			"Webhook Request Log",
			doc.name,
			"creation",
			frappe.utils.add_to_date(frappe.utils.now_datetime(), days=-days),
			update_modified=False,
		)
		logs[key] = doc.name
	frappe.db.commit()
	jobs.purge_old_data(now)
	R.check(
		"za the Webhook Request Log rows of bookings older than mail_body_retention_days (30) are deleted, newer ones kept",
		not frappe.db.exists("Webhook Request Log", logs["old"])
		and frappe.db.exists("Webhook Request Log", logs["new"]),
	)
	idle_started = time.perf_counter()
	for _i in range(5):
		jobs.purge_old_data(now)
	R.check(
		"za an idle run is cheap (a handful of indexed queries)",
		(time.perf_counter() - idle_started) / 5 < 0.5,
		round((time.perf_counter() - idle_started) / 5, 3),
	)

	# a Pending request has no expiry and stays; a confirmed erasure that is not finished stays, is retried and flagged
	from foss_booking.privacy import erasure

	pending = insert("Booking Data Request", kind="Export", status="Pending")
	frappe.db.sql(
		"update `tabBooking Data Request` set creation = %s where name = %s",
		(frappe.utils.add_to_date(frappe.utils.now_datetime(), days=-30), pending.name),
	)
	stuck = insert(
		"Booking Data Request",
		kind="Erase",
		status="Used",
		used_at=db_now - timedelta(days=2),
		expires_at=db_now - timedelta(days=9),
	)
	frappe.db.commit()
	stuck_booking = make_booking("stuck", 4, 14)
	frappe.db.set_value(
		"Booking", stuck_booking, {"erasure_status": "Erasing", "erasure_request": stuck.name}
	)
	frappe.db.commit()
	jobs.purge_old_data(now)
	R.check(
		"za the purge keeps a Pending request without an expiry and a confirmed erasure whose booking is still Erasing",
		frappe.db.exists("Booking Data Request", pending.name)
		and frappe.db.exists("Booking Data Request", stuck.name),
	)
	frappe.db.sql(
		"update `tabBooking Data Request` set modified = %s where name = %s",
		(frappe.utils.add_to_date(frappe.utils.now_datetime(), hours=-2), stuck.name),
	)
	frappe.db.commit()
	reset_counters()
	real_erase, erasure.erase_booker = (
		erasure.erase_booker,
		lambda *a, **k: 0,
	)  # an erasure that never finishes
	try:
		jobs.process_data_requests(now)
		jobs.process_data_requests(now)
	finally:
		erasure.erase_booker = real_erase
	alerts = [m for m in read_mails(stuck_booking) if m["subject"].startswith("Запис потребує уваги")]
	R.check(
		"za a confirmed erasure still not done after a day is retried by the sweep and the owner is mailed ONCE a day",
		len(alerts) == 1 and alerts[0]["to"] == [OWNER],
		[m["to"] for m in alerts],
	)
	frappe.db.set_value("Booking", stuck_booking, {"erasure_status": "Erased", "erasure_request": None})
	frappe.db.commit()
	jobs.purge_old_data(now)
	R.check(
		"za once its bookings are no longer Erasing the old request is deleted",
		not frappe.db.exists("Booking Data Request", stuck.name),
	)
	del before_queue


# --- zb: the tz recheck ---------------------------------------------------------------------------------------------


def scenario_zb():
	from datetime import timezone as tz

	from foss_booking.booking_core import logic, tzrecheck

	priv_fixtures()
	priv_settings()
	now = datetime.now(UTC)
	summer = make_booking("tzsummer", 3, 0, with_answer=False)
	winter = make_booking("tzwinter", 3, 1, with_answer=False)
	cancelled = make_booking("tzcancelled", 3, 2, with_answer=False)
	from foss_booking.booking_core import service

	service.cancel_booking(cancelled, by="Staff")
	hold = make_booking("tzhold", 3, 3, with_answer=False)
	frappe.db.set_value(
		"Booking",
		hold,
		{
			"status": "Pending confirmation",
			"hold_expires_at": datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
		},
	)
	frappe.db.commit()
	starts = {
		n: frappe.db.get_value(
			"Booking",
			n,
			["start_utc", "status", "start_local", "start_utc_offset_minutes", "schedule_zone"],
			as_dict=True,
		)
		for n in (summer, winter, hold)
	}
	queue_before = frappe.db.count("Email Queue")
	R.check(
		"zb unchanged rules: nothing is flagged and nothing is mailed",
		tzrecheck.recheck_future_bookings(now) == 0
		and frappe.db.count("Email Queue") == queue_before
		and frappe.db.get_value("Booking", summer, "status") == "Confirmed",
	)
	set_settings(enabled=0)
	R.check("zb the job exits at once when the app is off", tzrecheck.recheck_future_bookings(now) == 0)
	set_settings(enabled=1)
	# a simulated change of the rules: Kyiv stays on +03:00 all year (the winter bookings would move)
	real = logic.load_zone
	logic.load_zone = lambda name: tz(timedelta(hours=3)) if name == KYIV else real(name)
	try:
		flagged = tzrecheck.recheck_future_bookings(now)
	finally:
		logic.load_zone = real
	frappe.db.rollback()
	rows = {
		n: frappe.db.get_value(
			"Booking", n, ["status", "attention_reason", "start_utc", "end_utc"], as_dict=True
		)
		for n in (summer, winter, cancelled, hold)
	}
	summer_offset = starts[summer].start_utc_offset_minutes
	expected = {n for n in (summer, winter) if starts[n].start_utc_offset_minutes != 180}
	flagged_names = {n for n, r in rows.items() if r.status == "Needs attention"}
	R.check(
		"zb a simulated tz shift flags exactly the Confirmed bookings whose instant would move (offset not +03:00)",
		flagged_names == expected and flagged >= len(expected) and expected,
		(flagged_names, expected, summer_offset),
	)
	R.check(
		"zb a flagged booking: reason tz_rules, its stored instant and cells are NOT moved",
		all(
			rows[n].attention_reason == "tz_rules"
			and rows[n].start_utc == starts[n].start_utc
			and frappe.db.count("Booking Slot Cell", {"booking": n}) > 0
			for n in expected
		),
		{n: (rows[n].attention_reason, str(rows[n].start_utc)) for n in expected},
	)
	R.check(
		"zb a Cancelled booking and an open hold are not flagged",
		rows[cancelled].status == "Cancelled" and rows[hold].status == "Pending confirmation",
	)
	attention = {
		n: [m for m in read_mails(n) if m["subject"].startswith("Запис потребує уваги")] for n in expected
	}
	R.check(
		"zb the owner is mailed once per flagged booking, nobody else",
		all(len(mails) == 1 and mails[0]["to"] == [OWNER] for mails in attention.values()),
		{n: [m["to"] for m in mails] for n, mails in attention.items()},
	)
	R.check(
		"zb a second run flags nothing more and mails nothing (the status changed)",
		tzrecheck.recheck_future_bookings(now) == 0,
	)
	del summer_offset


# --- cleanup ----------------------------------------------------------------------------------------------------


def teardown(since):
	"""Remove what the M3c scenarios made (before `common.teardown`, which removes the bookings and the fixtures)."""
	frappe.set_user("Administrator")
	frappe.db.rollback()
	connections = frappe.get_all(
		"Booking Calendar Connection", filters={"label": ["like", f"{PREFIX}%"]}, pluck="name"
	)
	if connections:
		frappe.db.delete("Booking Busy Interval", {"connection": ["in", connections]})
		frappe.db.sql(
			"delete from `__Auth` where doctype = 'Booking Calendar Connection' and name in %s",
			(tuple(connections),),
		)
		frappe.db.delete("Booking Calendar Connection", {"name": ["in", connections]})
	frappe.db.sql(
		"delete from `tabBooking Resource Connection` where parenttype = 'Booking Resource' and connection is not null and connection not in (select name from `tabBooking Calendar Connection`)"
	)
	requests = frappe.get_all("Booking Data Request", filters={"creation": [">=", since]}, pluck="name")
	if requests:
		queue = frappe.get_all(
			"Email Queue",
			filters={"reference_doctype": "Booking Data Request", "reference_name": ["in", requests]},
			pluck="name",
		)
		if queue:
			frappe.db.delete("Email Queue Recipient", {"parent": ["in", queue]})
			frappe.db.delete("Email Queue", {"name": ["in", queue]})
		frappe.db.delete("Booking Data Request", {"name": ["in", requests]})
	frappe.db.sql(
		"delete from `tabEmail Queue` where creation >= %s and reference_doctype = 'Booking Data Request'",
		since,
	)
	frappe.db.sql(
		"delete from `tabWebhook Request Log` where reference_document like 'BKG-%%' and creation >= %s",
		since,
	)
	frappe.db.sql("delete from `tabToDo` where reference_type = 'Booking' and creation >= %s", since)
	frappe.db.sql(
		"delete from `tabCommunication Link` where parent in (select name from `tabCommunication` "
		"where reference_doctype = 'Booking' and creation >= %s)",
		since,
	)
	frappe.db.sql(  # rows an earlier aborted run left without their parent
		"delete from `tabCommunication Link` where parenttype = 'Communication' and link_name like %s "
		"and parent not in (select name from `tabCommunication`)",
		f"{PREFIX} name%",
	)
	frappe.db.sql(
		"delete from `tabCommunication` where reference_doctype = 'Booking' and creation >= %s", since
	)
	frappe.db.sql("delete from `tabComment` where reference_doctype = 'Booking' and creation >= %s", since)
	for name in frappe.get_all(
		"File", filters={"attached_to_doctype": "Booking", "creation": [">=", since]}, pluck="name"
	):
		frappe.delete_doc("File", name, force=True, ignore_permissions=True)
	for name in frappe.get_all("Booking Question", filters={"label": ["like", f"{PREFIX}%"]}, pluck="name"):
		frappe.delete_doc("Booking Question", name, force=True, ignore_permissions=True)
	frappe.db.sql(
		"delete from `tabDeleted Document` where creation >= %s and deleted_doctype in ('Event', 'Lead', 'Contact', 'File')",
		since,
	)
	frappe.db.sql("delete from `tabError Log` where creation >= %s and method like 'Booking:%%'", since)
	frappe.db.commit()
