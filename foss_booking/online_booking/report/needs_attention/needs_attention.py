"""Script report "Needs Attention": bookings that need the staff - flagged by the system (time zone rules moved
them, a late payment), an e-mail that was not sent, or an ERPNext link that failed."""

import frappe
from frappe import _

from foss_booking.reports import data, logic

STATUSES = ("Needs attention",)
MSG_TZ_RULES = "The time zone rules changed"
MSG_LATE_PAYMENT = "Late payment"
REASONS = {"tz_rules": MSG_TZ_RULES, "late_payment": MSG_LATE_PAYMENT}
MSG_MAIL = "The e-mail was not sent"
MSG_LINK = "The ERPNext link failed"


def reasons(row):
	"""The translated reasons of a row, joined."""
	found = []
	if row.status == "Needs attention":
		found.append(_(REASONS[row.attention_reason]) if row.attention_reason in REASONS else _(row.status))
	if row.mail_failed:
		found.append(_(MSG_MAIL))
	if row.erp_link_failed:
		found.append(_(MSG_LINK))
	return "; ".join(found)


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
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 120},
		{"label": _("Reason"), "fieldname": "reason", "fieldtype": "Data", "width": 280},
	]


def attention_rows(filters, zone):
	"""`(first, last, rows)`: the bookings of the range (default 30 days back to a year ahead) that need attention."""
	first, last = data.date_range(filters, zone, back=30, forward=365)
	low, high = logic.day_bounds(zone, first, last)
	rows = data.fetch(
		low,
		high,
		statuses=STATUSES,
		flags=True,
		specialist=filters.specialist,
		event_type=filters.event_type,
		fields="b.booker_name, b.attention_reason, b.mail_failed, b.erp_link_failed",
	)
	return rows


def execute(filters=None):
	filters = frappe._dict(filters or {})
	zone = data.zone()
	rows = attention_rows(filters, zone)
	people = data.specialists_of(rows, extra=True)
	services = data.titles("Booking Event Type", [r.event_type for r in rows])
	names = data.titles("Booking Specialist", [n for group in people.values() for n in group])
	result = [
		{
			"name": r.name,
			"start": data.local_text(r.start_utc, zone),
			"service": logic.csv_safe(services.get(r.event_type, r.event_type)),
			"specialists": logic.csv_safe(", ".join(names.get(n, n) for n in people[r.name])),
			"booker": logic.csv_safe(r.booker_name),
			"status": _(r.status),
			"reason": logic.csv_safe(reasons(r)),
		}
		for r in rows
	]
	return columns(zone), result, data.zone_note(zone)
