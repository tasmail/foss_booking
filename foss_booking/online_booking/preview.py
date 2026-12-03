"""Preview slots (M2): the M1 engine run on the stored data of one service, one day; nothing is written."""

from datetime import datetime, time, timedelta, timezone

import frappe
from frappe import _

from foss_booking.engine.tz import first_instant, load_zone, next_day_start
from foss_booking.preview_core import OVERRIDE_KEYS, preview
from foss_booking.rules import (
	CUSTOMER_CHOOSES,
	MSG_DATE,
	RuleError,
	check_preview_date,
	check_zone,
	parse_date,
)
from foss_booking.utils import rule_errors

ACTIVE = ("Pending confirmation", "Pending payment", "Confirmed")
HOLDS = ("Pending confirmation", "Pending payment")
OVERRIDE_FIELDS = dict(
	zip(
		OVERRIDE_KEYS,
		("buffer_before", "buffer_after", "min_notice_minutes", "horizon_days", "daily_limit"),
		strict=True,
	)
)


def _naive_utc(instant):
	return instant.astimezone(timezone.utc).replace(tzinfo=None)


def _bookings(names, low, high, now, exclude=None):
	"""Active bookings (live holds only) in the range, as `{specialist: [(start, end, blocked_start, blocked_end)]}`
	for the specialists `names`; a participant row of a collective booking counts for its specialist too."""
	filters = {"status": ["in", ACTIVE], "start_utc": ["between", [low, high]]}
	if exclude:
		filters["name"] = ["!=", exclude]
	rows = frappe.get_all(
		"Booking",
		filters=filters,
		fields=[
			"name",
			"specialist",
			"status",
			"hold_expires_at",
			"start_utc",
			"end_utc",
			"blocked_start_utc",
			"blocked_end_utc",
		],
	)
	rows = [r for r in rows if not (r.status in HOLDS and r.hold_expires_at and r.hold_expires_at < now)]
	people = {r.name: {r.specialist} for r in rows}
	for row in frappe.get_all(
		"Booking Specialist Row",
		filters={"parent": ["in", list(people)]},
		fields=["parent", "specialist"],
		parent_doctype="Booking",
	):
		people[row.parent].add(row.specialist)
	result = {name: [] for name in names}
	for r in rows:
		for name in people[r.name] & set(names):
			result[name].append((r.start_utc, r.end_utc, r.blocked_start_utc, r.blocked_end_utc))
	return result


def _busy(specialist, low, high):
	connections = [row.connection for row in specialist.calendar_connections if row.use_for_busy]
	if connections:  # a disabled connection is not asked
		connections = frappe.get_all(
			"Booking Calendar Connection",
			filters={"name": ["in", connections], "status": ["!=", "Disabled"]},
			pluck="name",
		)
	if not connections:
		return []
	rows = frappe.get_all(
		"Booking Busy Interval",
		filters={"connection": ["in", connections], "start_utc": ["<", high], "end_utc": [">", low]},
		fields=["start_utc", "end_utc"],
	)
	return [(r.start_utc, r.end_utc) for r in rows]


def _member(row, specialist, schedule, bookings, busy):
	return {
		"id": specialist.name,
		"capacity": specialist.capacity,
		"schedule": {
			"zone": schedule.time_zone,
			"weekly": [(r.weekday, r.from_time, r.to_time) for r in schedule.weekly],
			"overrides": [(r.date, r.unavailable, r.from_time, r.to_time) for r in schedule.overrides],
			"closed_days": [r.date for r in schedule.closed_days],
		},
		"time_off": [(r.from_datetime, r.to_datetime, r.all_day) for r in specialist.time_off],
		"bookings": bookings,
		"busy": busy,
		"override": {key: row.get(field) for key, field in OVERRIDE_FIELDS.items()},
	}


@frappe.whitelist()
def preview_slots(event_type, date, specialist=None, visitor_zone=None):
	"""Return the slots of a service on a business-zone date (`YYYY-MM-DD`) for a Booking Manager.

	For "Customer chooses" the slots are those of `specialist`; for a team service (round robin, collective) of all its
	specialists. `visitor_zone` adds the time in that zone to each slot. Read only."""
	if "Booking Manager" not in frappe.get_roles():
		frappe.throw(_("Only a Booking Manager can preview slots."), frappe.PermissionError)
	settings = frappe.get_cached_doc("Booking Settings")
	if not settings.business_time_zone:
		frappe.throw(_("Choose the business time zone first."))
	with rule_errors():
		if visitor_zone:
			check_zone(visitor_zone)
		try:
			day = parse_date(date)
		except ValueError as error:
			raise RuleError(MSG_DATE, date=date) from error
		check_preview_date(day)
	event = frappe.get_doc("Booking Event Type", event_type)
	rows = [
		row
		for row in event.specialists
		if frappe.db.get_value("Booking Specialist", row.specialist, "active")
	]
	if event.assignment == CUSTOMER_CHOOSES:
		if not specialist:
			frappe.throw(_("Choose a specialist."))
		if specialist not in [row.specialist for row in rows]:
			frappe.throw(_("{0} does not offer this service.").format(specialist))
	zone = load_zone(settings.business_time_zone)
	now = datetime.now(timezone.utc)
	low = _naive_utc(first_instant(zone, datetime.combine(day, time(0, 0))) - timedelta(days=2))
	high = _naive_utc(next_day_start(zone, day) + timedelta(days=2))
	names = [row.specialist for row in rows]
	booked = _bookings(names, low, high, _naive_utc(now))
	members = []
	for row in rows:
		person = frappe.get_doc("Booking Specialist", row.specialist)
		schedule = frappe.get_doc("Booking Availability Schedule", person.schedule)
		members.append(_member(row, person, schedule, booked[person.name], _busy(person, low, high)))
	slots = preview(
		{
			"assignment": event.assignment,
			"duration": event.duration_minutes,
			"step": event.slot_step_minutes,
			"buffer_before": event.buffer_before,
			"buffer_after": event.buffer_after,
			"min_notice": event.min_notice_minutes,
			"horizon_days": event.horizon_days,
			"daily_limit": event.daily_limit,
		},
		members,
		settings.business_time_zone,
		day,
		now,
		visitor_zone,
		bool(settings.buffers_may_overlap_time_off),
		specialist,
	)
	return {
		"zone": settings.business_time_zone,
		"visitor_zone": visitor_zone,
		"date": str(day),
		"slots": slots,
	}
