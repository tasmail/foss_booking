"""The number cards of the Workspace "Online Booking" (type Custom). Each one is counted for the user who looks: a
Booking Specialist sees the numbers of their own bookings. Needs a site: covered by `tests/integration`."""

from datetime import datetime, timedelta

import frappe

from foss_booking.reports import data, logic


def _card(value, fieldtype, report, **route_options):
	return {
		"value": value,
		"fieldtype": fieldtype,
		"route": ["query-report", report],
		"route_options": route_options,
	}


@frappe.whitelist()
def todays_bookings(filters=None):
	"""Bookings that start today (business zone) and take the time of a specialist."""
	zone = data.zone()
	day = data.today(zone)
	low, high = logic.day_bounds(zone, day, day)
	rows = data.fetch(low, high, statuses=logic.BOOKED)
	return _card(len(rows), "Int", "Upcoming Day List", date=day.isoformat())


@frappe.whitelist()
def upcoming_week(filters=None):
	"""Confirmed bookings that start in the next seven days (from now)."""
	zone = data.zone()
	now = datetime.now(logic.UTC).replace(tzinfo=None)
	rows = data.fetch(now, now + timedelta(days=7), statuses=logic.OPEN)
	day = data.today(zone)
	return _card(
		len(rows),
		"Int",
		"Booking List",
		from_date=day.isoformat(),
		to_date=(day + timedelta(days=7)).isoformat(),
	)


@frappe.whitelist()
def needing_attention(filters=None):
	"""Bookings that need the staff (the report "Needs Attention" with its default range)."""
	from foss_booking.online_booking.report.needs_attention.needs_attention import attention_rows

	return _card(len(attention_rows(frappe._dict(), data.zone())), "Int", "Needs Attention")


@frappe.whitelist()
def no_show_rate(filters=None):
	"""Percent of the visits of the last 30 days that were marked No-show."""
	zone = data.zone()
	first, last = data.last_days(zone, 30)
	low, high = logic.day_bounds(zone, first, last)
	rows = data.fetch(low, high, statuses=("Completed", "No-show"))
	missed = sum(1 for r in rows if r.status == "No-show")
	return _card(
		logic.no_show_rate(len(rows) - missed, missed),
		"Percent",
		"Cancellations and No-shows",
		from_date=first.isoformat(),
		to_date=last.isoformat(),
	)
