"""Script report "Bookings by Period": bookings per day, week or month of the business zone, by status. A
collective booking is counted once."""

import frappe
from frappe import _

from foss_booking.reports import data, logic

STATUS_COLUMNS = (
	("Confirmed", 110),
	("Needs attention", 140),
	("Completed", 110),
	("No-show", 100),
	("Cancelled", 110),
)


def columns():
	cols = [{"label": _("Period"), "fieldname": "period", "fieldtype": "Data", "width": 120}]
	cols += [
		{
			"label": _(status),
			"fieldname": status.lower().replace(" ", "_").replace("-", "_"),
			"fieldtype": "Int",
			"width": width,
		}
		for status, width in STATUS_COLUMNS
	]
	cols.append({"label": _("Total"), "fieldname": "total", "fieldtype": "Int", "width": 90})
	return cols


def count(filters, zone):
	"""The rows of the report for the filters: one per period."""
	group = filters.group_by if filters.group_by in logic.GROUPS else "Day"
	first, last = data.date_range(filters, zone)
	low, high = logic.day_bounds(zone, first, last)
	rows = data.fetch(
		low,
		high,
		statuses=logic.STATUSES,
		specialist=filters.specialist,
		event_type=filters.event_type,
		source=filters.source,
	)
	return logic.count_by_period([(r.start_utc, r.status) for r in rows], zone, first, last, group)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	zone = data.zone()
	periods = count(filters, zone)
	result = [
		{
			"period": p["label"],
			**{
				status.lower().replace(" ", "_").replace("-", "_"): p[status] for status, _w in STATUS_COLUMNS
			},
			"total": p["total"],
		}
		for p in periods
	]
	chart = {
		"data": {
			"labels": [p["label"] for p in periods],
			"datasets": [{"name": _("Total"), "values": [p["total"] for p in periods]}],
		},
		"type": "bar",
	}
	total = sum(p["total"] for p in periods)
	summary = [{"value": total, "label": _("Bookings"), "datatype": "Int"}]
	return columns(), result, data.zone_note(zone), chart, summary
