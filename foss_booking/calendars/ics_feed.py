"""The ICS-feed provider (plan 3.3). Needs a site: covered by `tests/integration`."""

import frappe

from foss_booking.calendars import connections, fetch
from foss_booking.calendars.netguard import FeedError, message_for, public_code
from foss_booking.calendars.provider import CalendarProvider


class IcsFeed(CalendarProvider):
	name = "ICS feed"

	def busy(self, connection, start_utc, end_utc):
		"""The stored busy intervals of the connection that touch the range (naive UTC datetimes)."""
		rows = frappe.get_all(
			"Booking Busy Interval",
			filters={"connection": connection, "start_utc": ["<", end_utc], "end_utc": [">", start_utc]},
			fields=["start_utc", "end_utc"],
			order_by="start_utc",
		)
		return [(row.start_utc, row.end_utc) for row in rows]

	def recheck(self, connection):
		return connections.refresh(connection, fetch.SHORT)

	def test(self, connection):
		"""A dry fetch: `{"ok", "code", "message" (English template), "events", "busy", "ignored"}`; nothing is stored."""
		try:
			parsed = connections.read_feed(connection)
		except FeedError as error:
			code = public_code(error.code)
			return {"ok": False, "code": code, "message": message_for(code)}
		return {
			"ok": True,
			"code": None,
			"events": parsed.events,
			"busy": len(parsed.intervals),
			"ignored": sum(parsed.skipped.values()),
		}
