"""Script report "Booking Lead Time": days between the creation of a booking and its start."""

import frappe
from frappe import _

from foss_booking.reports import data, logic

STATUSES = logic.BOOKED


def bucket_label(index):
	return (
		_("Less than 1 day"),
		_("1 to 3 days"),
		_("3 to 8 days"),
		_("8 to 31 days"),
		_("31 days or more"),
	)[index]


def columns(zone):
	return [
		{"label": _("Booking"), "fieldname": "name", "fieldtype": "Link", "options": "Booking", "width": 170},
		{
			"label": _("Created ({0})").format(data.zone_text(zone)),
			"fieldname": "created",
			"fieldtype": "Data",
			"width": 200,
		},
		{
			"label": _("Start ({0})").format(data.zone_text(zone)),
			"fieldname": "start",
			"fieldtype": "Data",
			"width": 170,
		},
		{
			"label": _("Lead time (days)"),
			"fieldname": "days",
			"fieldtype": "Float",
			"precision": 1,
			"width": 110,
		},
		{"label": _("Service", context="Booking"), "fieldname": "service", "fieldtype": "Data", "width": 160},
		{"label": _("Resource"), "fieldname": "resources", "fieldtype": "Data", "width": 160},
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
		resource=filters.resource,
		offer=filters.offer,
		source=filters.source,
		fields="b.created_utc",
	)
	services = data.titles("Booking Offer", [r.offer for r in rows])
	names = data.titles("Booking Resource", [r.resource for r in rows])
	result, days = [], []
	for r in rows:
		lead = logic.lead_days(r.created_utc, r.start_utc)
		if lead is None:
			continue
		days.append(lead)
		result.append(
			{
				"name": r.name,
				"created": data.local_text(r.created_utc, zone),
				"start": data.local_text(r.start_utc, zone),
				"days": lead,
				"service": logic.csv_safe(services.get(r.offer, r.offer)),
				"resources": logic.csv_safe(names.get(r.resource, r.resource or "")),
			}
		)
	stats = logic.lead_summary(days)
	counts = [0] * len(logic.BUCKETS)
	for value in days:
		counts[logic.lead_bucket(value)] += 1
	chart = {
		"data": {
			"labels": [bucket_label(i) for i in range(len(counts))],
			"datasets": [{"name": _("Bookings"), "values": counts}],
		},
		"type": "bar",
	}
	summary = [
		{"value": stats["count"], "label": _("Bookings"), "datatype": "Int"},
		{"value": stats["average"], "label": _("Average (days)"), "datatype": "Float"},
		{"value": stats["median"], "label": _("Median (days)"), "datatype": "Float"},
	]
	return columns(zone), result, data.zone_note(zone), chart, summary
