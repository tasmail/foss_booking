"""Script report "Upcoming Day List": the bookings of one day (business zone) in time order, for the specialist."""

from datetime import timedelta

import frappe
from frappe import _

from foss_booking.reports import data, logic

STATUSES = logic.BOOKED


def columns():
	return [
		{"label": _("Time"), "fieldname": "time", "fieldtype": "Data", "width": 110},
		{"label": _("Service"), "fieldname": "service", "fieldtype": "Data", "width": 150},
		{"label": _("Booker"), "fieldname": "booker", "fieldtype": "Data", "width": 160},
		{"label": _("Customer phone"), "fieldname": "phone", "fieldtype": "Data", "width": 170},
		{"label": _("Place"), "fieldname": "place", "fieldtype": "Data", "width": 150},
		{"label": _("Specialist"), "fieldname": "specialists", "fieldtype": "Data", "width": 200},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 110},
		{"label": _("Booking"), "fieldname": "name", "fieldtype": "Link", "options": "Booking", "width": 170},
	]


def day_rows(filters, zone):
	"""`(date, rows)` of the bookings of the filter `date` (default today), earliest first."""
	day = logic.parse_day(filters.date) if filters.date else data.today(zone)
	low, high = logic.day_bounds(zone, day, day)
	rows = data.fetch(
		low,
		high,
		statuses=STATUSES,
		specialist=filters.specialist,
		fields="b.booker_name, b.booker_phone, b.location_snapshot",
		overlap=True,  # a rental that is on today is listed today, not only on the day it began
	)
	return day, rows


def execute(filters=None):
	filters = frappe._dict(filters or {})
	zone = data.zone()
	day, rows = day_rows(filters, zone)
	people = data.specialists_of(rows, extra=True)
	services = data.titles("Booking Event Type", [r.event_type for r in rows])
	names = data.titles("Booking Specialist", [n for group in people.values() for n in group])
	result = [
		{
			"time": logic.time_text(
				data.local_text(r.start_utc, zone),
				data.local_text(r.end_utc, zone),
				long=(r.end_utc - r.start_utc) >= timedelta(days=1),
			),
			"service": logic.csv_safe(services.get(r.event_type, r.event_type)),
			"booker": logic.csv_safe(r.booker_name),
			"phone": logic.csv_safe(r.booker_phone),
			"place": logic.csv_safe(r.location_snapshot or ""),
			"specialists": logic.csv_safe(", ".join(names.get(n, n) for n in people[r.name])),
			"status": _(r.status),
			"name": r.name,
		}
		for r in rows
	]
	message = f"{frappe.utils.formatdate(day)} - {data.zone_note(zone)}"  # the date in the user format
	return columns(), result, message
