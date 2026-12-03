"""The calendar provider interface (plan 3.3). Pure: the implementations that need a database import lazily.

`busy(connection, start_utc, end_utc)` the busy intervals of a connection inside a range; `create`, `update`, `delete`
(a booking was written, moved, cancelled) and `test(connection)` (a dry fetch for the Desk button). Every network call has a
timeout and is made by a background job, except the final re-check of a booking request (short timeout, plan 2.3).
The ICS feed has no write path: the invitation mail of the notify module is its "create".
"""


class CalendarProvider:
	"""The interface. A method that a provider cannot do is a no-op, never an error."""

	name = ""

	def busy(self, connection, start_utc, end_utc):
		raise NotImplementedError

	def recheck(self, connection):
		"""Fetch the calendar again now, with the short timeout; returns the failure code or None."""
		raise NotImplementedError

	def create(self, booking):
		return None

	def update(self, booking):
		return None

	def delete(self, booking):
		return None

	def test(self, connection):
		raise NotImplementedError


def provider_for(name):
	"""The provider of a `Booking Calendar Connection.provider` value, or None when it is not built (Google and
	Microsoft are later releases)."""
	if name == "ICS feed":
		from foss_booking.calendars.ics_feed import IcsFeed

		return IcsFeed()
	return None
