"""Busy times of the ICS-feed connections in the database (plan 3.2, 3.3). Needs a site: covered by `tests/integration`.

`refresh(name)` fetches a feed and replaces the connection's `Booking Busy Interval` rows in ONE transaction (the old
rows stay when the fetch fails: the owner's fail policy decides what the booking pages do). The feed address is a secret: it
is read from the Password field here and nowhere else, and neither it nor any part of a response ever reaches a
log, an error message or a status. `unavailable` is the final re-check of the booking request.

One named lock per connection (`fbc:<name>`, taken without waiting) keeps two workers from fetching the same feed;
it is never held together with a booking's locks (the re-check runs before them, see `service._book_once`).
"""

from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils.password import get_decrypted_password

from foss_booking.booking_core import logic
from foss_booking.calendars import busy, fetch, schedule
from foss_booking.calendars.netguard import MSG_SKIPPED, FeedError, message_for, public_code
from foss_booking.calendars.provider import provider_for
from foss_booking.engine.tz import UTC, load_zone

DOCTYPE = "Booking Calendar Connection"
ICS = "ICS feed"
HIDE = "Hide the specialist"
CONNECTED, ATTENTION, DISABLED = "Connected", "Needs attention", "Disabled"
BUSY_FIELDS = (
	"name",
	"creation",
	"modified",
	"modified_by",
	"owner",
	"docstatus",
	"idx",
	"connection",
	"start_utc",
	"end_utc",
	"fetched_at",
)
fetcher = fetch.fetch_feed  # tests replace it with a fetcher that has an injected network layer


def _now():
	return datetime.now(UTC)


def horizon_days():
	"""How far ahead busy time is read: the longest horizon of a published service, at least 30 and at most 366 days."""
	longest = frappe.db.sql("select max(horizon_days) from `tabBooking Event Type` where is_published = 1")[
		0
	][0]
	return min(max(int(longest or 90), 30), 366)


def schedule_zone(specialist):
	"""The zone in which a floating time or an all-day event of the specialist's calendar is read."""
	name = frappe.db.get_value("Booking Specialist", specialist, "schedule")
	zone = frappe.db.get_value("Booking Availability Schedule", name, "time_zone") if name else None
	return load_zone(zone or frappe.db.get_single_value("Booking Settings", "business_time_zone") or "UTC")


def feed_url(name):
	return get_decrypted_password(DOCTYPE, name, "ics_url", raise_exception=False)


def read_feed(name, limits=fetch.DEFAULT, now=None):
	"""Fetch and read the feed of a connection. Returns `busy.Busy`; raises `FeedError` (never with the address)."""
	url = feed_url(name)
	if not url:
		raise FeedError("no_url")
	row = frappe.db.get_value(DOCTYPE, name, ["specialist", "tentative_busy"], as_dict=True)
	now = now or _now()
	low, high = now - timedelta(days=1), now + timedelta(days=horizon_days())
	text = fetcher(url, limits=limits)
	return busy.parse_busy(text, low, high, schedule_zone(row.specialist), bool(row.tentative_busy))


def _store(name, parsed, now, cache_minutes):
	stamp, user = frappe.utils.now(), frappe.session.user
	fetched = logic.to_db(now)
	rows = [
		(
			frappe.generate_hash(length=12),
			stamp,
			stamp,
			user,
			user,
			0,
			0,
			name,
			logic.to_db(a),
			logic.to_db(b),
			fetched,
		)
		for a, b in parsed.intervals
	]
	frappe.db.delete("Booking Busy Interval", {"connection": name})
	if rows:
		frappe.db.bulk_insert("Booking Busy Interval", list(BUSY_FIELDS), rows)
	ignored = sum(parsed.skipped.values())
	frappe.db.set_value(
		DOCTYPE,
		name,
		{
			"status": ATTENTION if ignored else CONNECTED,
			"last_success": fetched,
			"last_attempt": fetched,
			"last_error": _(MSG_SKIPPED).format(count=ignored) if ignored else "",
			"error_count": 0,
			"next_refresh_at": logic.to_db(schedule.next_refresh(now, cache_minutes, 0)),
		},
		update_modified=False,
	)


def _failed(name, code, errors, now, cache_minutes):
	frappe.db.set_value(
		DOCTYPE,
		name,
		{
			"status": ATTENTION,
			"last_attempt": logic.to_db(now),
			"last_error": _(message_for(public_code(code))),
			"error_count": errors + 1,
			"next_refresh_at": logic.to_db(schedule.next_refresh(now, cache_minutes, errors + 1)),
		},
		update_modified=False,
	)


def refresh(name, limits=fetch.DEFAULT, now=None):
	"""Fetch a connection now. Returns None when it worked, `"locked"` when another worker is on it, `"off"` when the
	connection is not an enabled ICS feed, or the failure code (`FeedError.code`, `"unexpected"`). Commits."""
	if not frappe.db.sql("select get_lock(%s, 0)", (f"fbc:{name}",))[0][0]:
		return "locked"
	try:
		row = frappe.db.get_value(
			DOCTYPE, name, ["provider", "status", "cache_minutes", "error_count"], as_dict=True
		)
		if not row or row.provider != ICS or row.status == DISABLED:
			return "off"
		now = now or _now()
		try:
			parsed = read_feed(name, limits, now)
		except FeedError as error:
			code = error.code
		except Exception as error:  # noqa: BLE001 - whatever fails must not stop the job; log the kind only
			code = "unexpected"
			frappe.log_error(title="Booking: calendar not read", message=type(error).__name__)
		else:
			code = None
		frappe.db.rollback()  # the fetch may have run long: a fresh snapshot, nothing pending
		if code is None:
			_store(name, parsed, now, row.cache_minutes)
		else:
			_failed(name, code, row.error_count or 0, now, row.cache_minutes)
		frappe.db.commit()
		return code
	except BaseException:
		frappe.db.rollback()
		raise
	finally:
		frappe.db.sql("select release_lock(%s)", (f"fbc:{name}",))


def live_connections(specialist):
	"""The enabled ICS-feed connections the specialist uses for busy time: `[{name, fail_policy, status, last_attempt,
	last_success}]`."""
	return frappe.db.sql(
		"""select c.name, c.fail_policy, c.status, c.last_attempt, c.last_success
		from `tabBooking Specialist Connection` sc join `tabBooking Calendar Connection` c on c.name = sc.connection
		where sc.parent = %s and sc.parenttype = 'Booking Specialist' and sc.use_for_busy = 1
		and c.provider = %s and c.status != %s""",
		(specialist, ICS, DISABLED),
		as_dict=True,
	)


def feed_hidden(specialist):
	"""Whether the fail policy of one of the specialist's feeds hides the specialist: policy `Hide the specialist` and
	the feed is not healthy (never read, failed, or read only in part)."""
	return any(
		c.fail_policy == HIDE and (c.status != CONNECTED or c.last_success is None)
		for c in live_connections(specialist)
	)


def unavailable(windows, now=None):
	"""The final re-check of a booking request (plan 2.3), outside any transaction that holds locks. `windows` is
	`{specialist: (blocked start, blocked end)}` (naive UTC). Each specialist that has a live feed gets it fetched with
	the short limits (not within `MIN_GAP_SECONDS` of the last attempt); returns the names that are busy in their window or,
	when the feed failed and its policy is `Hide the specialist`, not known to be free. A failed feed with the
	policy `Keep serving...` does not block: the last data is used and the status shows the problem."""
	now = now or _now()
	blocked = set()
	for specialist, (start, end) in windows.items():
		for conn in live_connections(specialist):
			if not schedule.recently_tried(logic.to_db(now), conn.last_attempt):
				provider_for(ICS).recheck(conn.name)  # the provider interface: a fetch with the short limits
			status = frappe.db.get_value(DOCTYPE, conn.name, "status")
			if conn.fail_policy == HIDE and status != CONNECTED:
				blocked.add(specialist)
			if frappe.db.exists(
				"Booking Busy Interval",
				{"connection": conn.name, "start_utc": ["<", end], "end_utc": [">", start]},
			):
				blocked.add(specialist)
	return blocked
