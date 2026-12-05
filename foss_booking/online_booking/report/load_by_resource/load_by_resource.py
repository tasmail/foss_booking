"""Script report "Load by Resource": the minutes that were booked against the minutes that were available (the
schedule of the resource in the range, closed days and time off taken out, clock changes exact)."""

import frappe
from frappe import _

from foss_booking.engine import Rules
from foss_booking.online_booking.preview import _member, person_schedule
from foss_booking.preview_core import engine_resources
from foss_booking.reports import data, logic
from foss_booking.schedule.lookup import unit_schedule_name

BASE = Rules(duration=60, step=60)  # only the schedule and the time off of the engine resource are used


def columns():
	return [
		{"label": _("Resource"), "fieldname": "resource", "fieldtype": "Data", "width": 200},
		{"label": _("Available (min)"), "fieldname": "available", "fieldtype": "Int", "width": 140},
		{"label": _("Booked (min)"), "fieldname": "booked", "fieldtype": "Int", "width": 130},
		{"label": _("Free (min)"), "fieldname": "free", "fieldtype": "Int", "width": 120},
		{"label": _("Load (%)"), "fieldname": "load", "fieldtype": "Float", "precision": 1, "width": 100},
	]


def people_in_scope(resource):
	"""The names of the resources to report: the filter, else all active ones; a Booking Resource only their own."""
	allowed = data.scope()
	filters = {"name": resource} if resource else {"active": 1}
	names = frappe.get_all("Booking Resource", filters=filters, pluck="name", order_by="title, name")
	return names if allowed is None else [n for n in names if n in allowed]


def available_for(name, low, high):
	"""The available minutes (times the seats) of one resource between the aware instants `low` and `high`."""
	person = frappe.get_doc("Booking Resource", name)
	zone = frappe.get_cached_doc("Booking Settings").business_time_zone
	schedule = person_schedule(person, zone, unit_schedule_name(person))
	if schedule is None:
		return 0
	member = engine_resources(BASE, [_member({}, person, schedule, [], [])])[0]
	return logic.available_minutes(member.schedule, member.time_off, low, high, member.capacity)


def load_rows(filters, zone):
	"""`(first, last, rows)`: one dict per resource with `name`, `available`, `booked`."""
	first, last = data.date_range(filters, zone)
	low, high = logic.day_bounds(zone, first, last)
	aware_low, aware_high = logic.aware(low), logic.aware(high)
	names = people_in_scope(filters.resource)
	booked = dict.fromkeys(names, 0)
	if names:
		rows = data.fetch(low, high, statuses=logic.BOOKED, resource=filters.resource, overlap=True)
		people = data.resources_of(rows, extra=True)
		for r in rows:
			minutes = logic.overlap_minutes(
				logic.aware(r.start_utc), logic.aware(r.end_utc), aware_low, aware_high
			)
			for name in people[r.name]:
				if name in booked:
					booked[name] += minutes
	return (
		first,
		last,
		[
			{"name": name, "available": available_for(name, aware_low, aware_high), "booked": booked[name]}
			for name in names
		],
	)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	zone = data.zone()
	_first, _last, rows = load_rows(filters, zone)
	titles = data.titles("Booking Resource", [r["name"] for r in rows])
	result = [
		{
			"resource": titles.get(r["name"], r["name"]),
			"available": r["available"],
			"booked": r["booked"],
			"free": max(0, r["available"] - r["booked"]),
			"load": logic.load_percent(r["booked"], r["available"]),
		}
		for r in rows
	]
	chart = {
		"data": {
			"labels": [r["resource"] for r in result],
			"datasets": [
				{"name": _("Available (min)"), "values": [r["available"] for r in result]},
				{"name": _("Booked (min)"), "values": [r["booked"] for r in result]},
			],
		},
		"type": "bar",
	}
	return columns(), result, data.zone_note(zone), chart
