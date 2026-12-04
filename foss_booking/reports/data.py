"""What the reports read from the database. Needs a site: covered by `tests/integration`.

Every report goes through `fetch`, which is permission-aware: a Booking Manager (or System Manager) reads all bookings,
a Booking Specialist only those of the specialists linked to their own user (as the main specialist or as a
participant of a collective booking), anyone else is refused. The date range is in the business zone, turned into a
half-open range of the indexed column `start_utc`; the other filters (status, service, source, specialist) only narrow
that range. The load of a collective booking is counted for every participant (each one is busy), a booking in a list
or a count only once.
"""

from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import getdate

from foss_booking.engine.tz import load_zone
from foss_booking.permissions import MANAGERS, own_specialists
from foss_booking.reports import logic

MAX_ROWS = 20000
MAX_DAYS = 800
MSG_NO_ZONE = "Choose the business time zone in Booking Settings first."
MSG_TOO_LONG = "Choose a range of at most {days} days."
MSG_TRUNCATED = "Only the first {rows} rows are shown; narrow the filters."


def zone():
	name = frappe.get_cached_doc("Booking Settings").business_time_zone
	if not name:
		frappe.throw(_(MSG_NO_ZONE))
	return name


def scope(user=None):
	"""`None` (all bookings) for a manager, the names of the user's own specialists for a Booking Specialist; anyone
	else is not allowed to read the reports."""
	roles = set(frappe.get_roles(user or frappe.session.user))
	if MANAGERS & roles:
		return None
	if "Booking Specialist" in roles:
		return own_specialists(user or frappe.session.user)
	frappe.throw(_("You are not allowed to read the booking reports."), frappe.PermissionError)


def today(zone_name):
	"""The current date in the business zone."""
	return datetime.now(logic.UTC).astimezone(load_zone(zone_name)).date()


def date_range(filters, zone_name, back=29, forward=0):
	"""`(first, last)` local dates from the filters `from_date` and `to_date`; a missing one is `back` days before and
	`forward` days after today (business zone)."""
	filters = filters or {}
	now = today(zone_name)
	first = getdate(filters.get("from_date")) if filters.get("from_date") else now - timedelta(days=back)
	last = getdate(filters.get("to_date")) if filters.get("to_date") else now + timedelta(days=forward)
	first, last = logic.clip_range(first, last)
	if (last - first).days > MAX_DAYS:
		frappe.throw(_(MSG_TOO_LONG).format(days=MAX_DAYS))
	return first, last


def _names(allowed, specialist):
	"""The specialists a query is limited to, or None for no limit. An empty list matches nothing."""
	if allowed is None:
		return [specialist] if specialist else None
	if specialist:
		return [specialist] if specialist in allowed else []
	return list(allowed)


def query(
	low,
	high,
	*,
	names=None,
	statuses=None,
	event_type=None,
	source=None,
	flags=False,
	fields="",
	order="b.start_utc, b.name",
	overlap=False,
):
	"""`(sql, args)` of the bookings with `low <= start_utc < high` (naive UTC; with `overlap` the rentals that are on during
	the range). `names` limits it to the bookings of
	those specialists (main or participant); `flags` adds the bookings with a failed e-mail or ERPNext link to the
	ones with a status in `statuses`. Kept apart from `fetch` so a test can EXPLAIN exactly this statement."""
	# `overlap`: a rental that is on during the range counts too (it began days ago); an appointment belongs to
	# the day it starts, as ever
	where = ["b.start_utc >= %(low)s", "b.start_utc < %(high)s"]
	if overlap:
		rentals = "select t.name from `tabBooking Event Type` t where t.booking_mode = 'Rental'"
		where = [
			(
				"((b.start_utc >= %(low)s and b.start_utc < %(high)s) or "
				f"(b.start_utc < %(low)s and b.end_utc > %(low)s and b.event_type in ({rentals})))"
			)
		]
	args = {"low": low, "high": high}
	if flags:
		where.append("(b.status in %(statuses)s or b.mail_failed = 1 or b.erp_link_failed = 1)")
		args["statuses"] = tuple(statuses or ())
	elif statuses:
		where.append("b.status in %(statuses)s")
		args["statuses"] = tuple(statuses)
	if event_type:
		where.append("b.event_type = %(event_type)s")
		args["event_type"] = event_type
	if source:
		where.append("b.source = %(source)s")
		args["source"] = source
	if names is not None:
		where.append(
			"(b.specialist in %(names)s or b.name in (select r.parent from `tabBooking Specialist Row` r "
			"where r.parenttype = 'Booking' and r.specialist in %(names)s))"
		)
		args["names"] = tuple(names)
	columns = "b.name, b.start_utc, b.end_utc, b.status, b.specialist, b.event_type, b.source"
	if fields:
		columns += f", {fields}"
	sql = (
		f"select {columns} from `tabBooking` b where {' and '.join(where)} "
		f"order by {order} limit {MAX_ROWS + 1}"
	)
	return sql, args


def fetch(low, high, *, statuses=None, specialist=None, event_type=None, source=None, **options):
	"""The bookings with `low <= start_utc < high` (naive UTC) as dicts, one row each, with the permission rules
	applied: `scope()` decides who sees what, `specialist` narrows it. See `query` for the options."""
	names = _names(scope(), specialist)
	if names is not None and not names:
		return []
	sql, args = query(
		low, high, names=names, statuses=statuses, event_type=event_type, source=source, **options
	)
	rows = frappe.db.sql(sql, args, as_dict=True)
	if len(rows) > MAX_ROWS:
		frappe.msgprint(_(MSG_TRUNCATED).format(rows=MAX_ROWS), alert=True)
		rows = rows[:MAX_ROWS]
	return rows


def participants(names):
	"""`{booking: [specialist, ...]}`: the main specialist first, then the others of a collective booking."""
	result = {}
	names = list(names)
	for start in range(0, len(names), 1000):
		chunk = names[start : start + 1000]
		for row in frappe.db.sql(
			"select r.parent, r.specialist from `tabBooking Specialist Row` r "
			"where r.parenttype = 'Booking' and r.parent in %(parents)s order by r.idx",
			{"parents": tuple(chunk)},
			as_dict=True,
		):
			result.setdefault(row.parent, []).append(row.specialist)
	return result


def specialists_of(rows, extra):
	"""`{booking: [specialist names]}` for fetched `rows`: the main one, then the participants not yet named."""
	others = participants(row.name for row in rows) if extra else {}
	found = {}
	for row in rows:
		people = [row.specialist, *others.get(row.name, [])]
		found[row.name] = list(dict.fromkeys(p for p in people if p))
	return found


def titles(doctype, names):
	"""`{name: title}` of Booking Event Type or Booking Specialist records."""
	names = list({n for n in names if n})
	if not names:
		return {}
	return {
		row.name: row.title or row.name
		for row in frappe.get_all(doctype, filters={"name": ["in", names]}, fields=["name", "title"])
	}


def local_text(value, zone_name, seconds=False):
	"""`YYYY-MM-DD HH:MM` of a naive UTC datetime in the business zone ('' when empty)."""
	if not value:
		return ""
	return logic.to_local(frappe.utils.get_datetime(value), zone_name).strftime(
		"%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M"
	)


def zone_text(zone_name):
	"""A name for people, never the raw id: `Kyiv, UTC+2`."""
	from datetime import timezone

	from foss_booking.notify.layout import zone_label

	return zone_label(load_zone(zone_name), datetime.now(timezone.utc))


def zone_note(zone_name):
	return _("Times are in {0}").format(zone_text(zone_name))


def day_span(first, last):
	return (last - first).days + 1


def last_days(zone_name, days):
	"""`(first, last)` dates of the last `days` days up to and including today."""
	last = today(zone_name)
	return last - timedelta(days=days - 1), last
