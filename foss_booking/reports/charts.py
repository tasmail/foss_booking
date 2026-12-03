"""The charts of the Workspace "Online Booking" (Dashboard Chart Source methods): the last 30 days, counted for the
user who looks (a Booking Specialist sees their own bookings). Needs a site: covered by `tests/integration`."""

import frappe
from frappe import _

from foss_booking.reports import data, logic

DAYS = 30


def _last_rows():
	zone = data.zone()
	first, last = data.last_days(zone, DAYS)
	low, high = logic.day_bounds(zone, first, last)
	return zone, first, last, data.fetch(low, high, statuses=logic.BOOKED)


def _chart(counts, name):
	return {
		"labels": [label for label, _count in counts],
		"datasets": [{"name": name, "values": [count for _label, count in counts]}],
	}


@frappe.whitelist()
def per_day(**kwargs):
	"""Bookings per day, the last 30 days."""
	zone, first, last, rows = _last_rows()
	counts = logic.count_by_period([(r.start_utc, r.status) for r in rows], zone, first, last, "Day")
	return _chart([(c["label"], c["total"]) for c in counts], _("Bookings"))


@frappe.whitelist()
def by_service(**kwargs):
	"""Bookings per service, the last 30 days."""
	_zone, _first, _last, rows = _last_rows()
	names = data.titles("Booking Event Type", [r.event_type for r in rows])
	counts = logic.count_by_key(names.get(r.event_type, r.event_type) for r in rows)
	return _chart(counts, _("Bookings"))


@frappe.whitelist()
def by_specialist(**kwargs):
	"""Bookings per specialist (the main one of a collective booking), the last 30 days."""
	_zone, _first, _last, rows = _last_rows()
	names = data.titles("Booking Specialist", [r.specialist for r in rows])
	counts = logic.count_by_key(names.get(r.specialist, r.specialist) for r in rows)
	return _chart(counts, _("Bookings"))
