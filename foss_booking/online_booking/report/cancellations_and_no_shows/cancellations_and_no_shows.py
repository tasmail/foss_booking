"""Script report "Cancellations and No-shows": the cancelled and no-show bookings of a range and the no-show rate."""

import frappe
from frappe import _

from foss_booking.reports import data, logic

STATUSES = ("Cancelled", "No-show", "Completed")  # Completed only feeds the rate


def columns(zone):
	return [
		{"label": _("Booking"), "fieldname": "name", "fieldtype": "Link", "options": "Booking", "width": 170},
		{
			"label": _("Start ({0})").format(data.zone_text(zone)),
			"fieldname": "start",
			"fieldtype": "Data",
			"width": 170,
		},
		{"label": _("Service"), "fieldname": "service", "fieldtype": "Data", "width": 160},
		{"label": _("Specialist"), "fieldname": "specialists", "fieldtype": "Data", "width": 160},
		{"label": _("Booker"), "fieldname": "booker", "fieldtype": "Data", "width": 160},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 110},
		{"label": _("Cancelled by"), "fieldname": "cancelled_by", "fieldtype": "Data", "width": 110},
		{"label": _("Cancel reason"), "fieldname": "reason", "fieldtype": "Data", "width": 240},
	]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	zone = data.zone()
	first, last = data.date_range(filters, zone)
	low, high = logic.day_bounds(zone, first, last)
	rows = data.fetch(
		low,
		high,
		statuses=STATUSES,
		specialist=filters.specialist,
		event_type=filters.event_type,
		source=filters.source,
		fields="b.booker_name, b.cancelled_by, b.cancel_reason",
	)
	completed = sum(1 for r in rows if r.status == "Completed")
	shown = [r for r in rows if r.status != "Completed"]
	cancelled = sum(1 for r in shown if r.status == "Cancelled")
	no_show = len(shown) - cancelled
	people = data.specialists_of(shown, extra=True)
	services = data.titles("Booking Event Type", [r.event_type for r in shown])
	names = data.titles("Booking Specialist", [n for group in people.values() for n in group])
	result = [
		{
			"name": r.name,
			"start": data.local_text(r.start_utc, zone),
			"service": logic.csv_safe(services.get(r.event_type, r.event_type)),
			"specialists": logic.csv_safe(", ".join(names.get(n, n) for n in people[r.name])),
			"booker": logic.csv_safe(r.booker_name),
			"status": _(r.status),
			"cancelled_by": _(r.cancelled_by) if r.cancelled_by else "",
			"reason": logic.csv_safe(r.cancel_reason or ""),
		}
		for r in shown
	]
	rate = logic.no_show_rate(completed, no_show)
	summary = [
		{"value": cancelled, "label": _("Cancelled"), "datatype": "Int", "indicator": "orange"},
		{"value": no_show, "label": _("No-show"), "datatype": "Int", "indicator": "red"},
		{"value": rate, "label": _("No-show rate (%)"), "datatype": "Float", "indicator": "blue"},
	]
	return columns(zone), result, data.zone_note(zone), None, summary
