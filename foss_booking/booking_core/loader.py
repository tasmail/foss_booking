"""Engine input from the database: one `Context` per service, with the rules, the specialists and what blocks them.

Reads only. The same loading serves `get_free_slots`, the re-check of `book`, `reschedule_booking` (which leaves out
the booking being moved) and the staff override.
"""

from dataclasses import dataclass, field
from datetime import timedelta

import frappe

from foss_booking.booking_core import logic
from foss_booking.booking_core.errors import MSG_NO_EVENT, MSG_NO_ZONE, BookingError
from foss_booking.calendars import connections
from foss_booking.online_booking.preview import (
	OVERRIDE_FIELDS,
	_bookings,
	_busy,
	_member,
	person_schedule,
)
from foss_booking.preview_core import base_rules, engine_specialists
from foss_booking.rules import ENGINE_MODES
from foss_booking.schedule.lookup import schedule_name

MARGIN = timedelta(days=2)  # bookings are read this far around the range (buffers are at most a day)


@dataclass
class Context:
	settings: object
	event: object
	mode: str
	zone: str  # the business time zone
	rules: object  # engine `Rules`
	specialists: list  # engine `Specialist`s in sort order
	people: dict  # specialist name -> Booking Specialist doc
	zones: dict  # specialist name -> the IANA zone of its schedule
	override: dict = field(default_factory=dict)  # specialist name -> the row of the service's table
	owner_pending_since: object = (
		None  # a rental request with a decision deadline from the start (no e-mail step)
	)

	def buffers(self, name):
		"""`(buffer_before, buffer_after)` that apply to a specialist for this service."""
		row = self.override.get(name) or {}
		return (
			row.get("buffer_before") or self.event.buffer_before or 0,
			row.get("buffer_after") or self.event.buffer_after or 0,
		)

	def daily_limit(self, name):
		"""The daily limit that applies to a specialist for this service (0 = none)."""
		return (self.override.get(name) or {}).get("daily_limit") or self.event.daily_limit or 0

	def capacity(self, name):
		return self.people[name].capacity or 1


def active_rows(event):
	"""The service's specialists that are active and not hidden by the fail policy of their calendar feed."""
	return [
		row
		for row in event.specialists
		if frappe.db.get_value("Booking Specialist", row.specialist, "active")
		and not connections.feed_hidden(row.specialist)
	]


def load_context(event_type, low, high, now, exclude=None):
	"""Load a service with its active specialists and what blocks them between the naive UTC datetimes `low` and
	`high` (widened by `MARGIN`); `now` is naive UTC; the booking `exclude` is left out (a reschedule)."""
	settings = frappe.get_cached_doc("Booking Settings")
	if not settings.business_time_zone:
		raise BookingError(MSG_NO_ZONE)
	if not isinstance(event_type, str) or not frappe.db.exists("Booking Event Type", event_type):
		raise BookingError(MSG_NO_EVENT)
	event = frappe.get_doc("Booking Event Type", event_type)
	rows = active_rows(event)
	names = [row.specialist for row in rows]
	low, high = low - MARGIN, high + MARGIN
	booked = _bookings(names, low, high, now, exclude)
	members, people, zones, override = [], {}, {}, {}
	for row in rows:
		person = frappe.get_doc("Booking Specialist", row.specialist)
		schedule = person_schedule(person, settings.business_time_zone, schedule_name(person, event))
		members.append(_member(row, person, schedule, booked[person.name], _busy(person, low, high)))
		people[person.name] = person
		zones[person.name] = schedule.time_zone
		override[person.name] = {key: row.get(field) for key, field in OVERRIDE_FIELDS.items()}
	base = base_rules(
		{
			"duration": event.duration_minutes,
			"step": event.slot_step_minutes,
			"buffer_before": event.buffer_before,
			"buffer_after": event.buffer_after,
			"min_notice": event.min_notice_minutes,
			"horizon_days": event.horizon_days,
			"daily_limit": event.daily_limit,
		},
		bool(settings.buffers_may_overlap_time_off),
	)
	return Context(
		settings=settings,
		event=event,
		mode=ENGINE_MODES[event.assignment],
		zone=settings.business_time_zone,
		rules=base,
		specialists=engine_specialists(base, members),
		people=people,
		zones=zones,
		override=override,
	)


def last_booked(event_type, names):
	"""`{specialist: start of its latest active booking of the service (aware UTC)}` for the round robin order."""
	rows = frappe.db.sql(
		"""select specialist, max(start_utc) from `tabBooking`
		where event_type = %(event)s and status in %(active)s and specialist in %(names)s group by specialist""",
		{"event": event_type, "active": logic.ACTIVE, "names": tuple(names) or ("",)},
	)
	return {name: logic.from_db(start) for name, start in rows}
