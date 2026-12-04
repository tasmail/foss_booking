"""Script report "Booking List": the bookings of a date range (business zone), with filters. A Booking Specialist
sees only their own bookings, a Booking Manager all of them."""

import frappe
from frappe import _

from foss_booking.reports import data, logic

EXTRA = (
	"b.booker_name, b.booker_email, b.booker_phone, b.duration_minutes, b.created_utc, "
	"b.hold_expires_at, b.owner_pending_since"
)


def columns(zone):
	return [
		{"label": _("Booking"), "fieldname": "name", "fieldtype": "Link", "options": "Booking", "width": 170},
		{
			"label": _("Start ({0})").format(data.zone_text(zone)),
			"fieldname": "start",
			"fieldtype": "Data",
			"width": 170,
		},
		{
			"label": _("End ({0})").format(data.zone_text(zone)),
			"fieldname": "end",
			"fieldtype": "Data",
			"width": 170,
		},
		{"label": _("Service"), "fieldname": "service", "fieldtype": "Data", "width": 160},
		{"label": _("Specialist"), "fieldname": "specialists", "fieldtype": "Data", "width": 200},
		{"label": _("Booker"), "fieldname": "booker", "fieldtype": "Data", "width": 160},
		{"label": _("Customer e-mail"), "fieldname": "email", "fieldtype": "Data", "width": 270},
		{"label": _("Customer phone"), "fieldname": "phone", "fieldtype": "Data", "width": 170},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 130},
		{
			"label": _("Decide by ({0})").format(data.zone_text(zone)),
			"fieldname": "decide_by",
			"fieldtype": "Data",
			"width": 170,
		},
		{"label": _("Source"), "fieldname": "source", "fieldtype": "Data", "width": 80},
		{"label": _("Duration (min)"), "fieldname": "duration", "fieldtype": "Int", "width": 120},
		{
			"label": _("Created ({0})").format(data.zone_text(zone)),
			"fieldname": "created",
			"fieldtype": "Data",
			"width": 200,
		},
	]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	zone = data.zone()
	first, last = data.date_range(filters, zone, back=30, forward=30)
	low, high = logic.day_bounds(zone, first, last)
	rows = data.fetch(
		low,
		high,
		statuses=[filters.status] if filters.status else None,
		specialist=filters.specialist,
		event_type=filters.event_type,
		source=filters.source,
		fields=EXTRA,
	)
	people = data.specialists_of(rows, extra=True)
	services = data.titles("Booking Event Type", [r.event_type for r in rows])
	names = data.titles("Booking Specialist", [n for group in people.values() for n in group])
	result = [
		{
			"name": r.name,
			"start": data.local_text(r.start_utc, zone),
			"end": data.local_text(r.end_utc, zone),
			"service": logic.csv_safe(services.get(r.event_type, r.event_type)),
			"specialists": logic.csv_safe(", ".join(names.get(n, n) for n in people[r.name])),
			"booker": logic.csv_safe(r.booker_name),
			"email": logic.csv_safe(r.booker_email),
			"phone": logic.csv_safe(r.booker_phone),
			"status": _(r.status),
			# a rental request that waits for the owner: the moment it expires
			"decide_by": data.local_text(r.hold_expires_at, zone)
			if r.owner_pending_since and r.status == "Pending confirmation"
			else "",
			"source": _(r.source) if r.source else "",
			"duration": r.duration_minutes,
			"created": data.local_text(r.created_utc, zone),
		}
		for r in rows
	]
	return columns(zone), result, data.zone_note(zone)
