"""The scheduler job of the booking core: `expire_holds` (plan 2.3, hold lock protocol H1 - H3)."""

from datetime import datetime

import frappe

from foss_booking.booking_core import cells, logic
from foss_booking.engine.tz import UTC

BATCH = 200  # holds expired per run; a full batch queues the next run


def expire_holds(now=None):
	"""Expire the holds whose time is over and free their cells. Returns how many were expired. `now` is an aware datetime (tests).

	Exits at once when the app is switched off or one indexed query finds nothing (the cost of an idle site). Takes
	at most `BATCH` rows per run, re-queues itself only when the batch was full. H1: the names without locks
	(`hold_expires_at` index); H2 and H3: lock the rows in `name` order, re-check, delete the cells, set Expired."""
	if not frappe.db.get_single_value("Booking Settings", "enabled"):
		return 0
	now = logic.to_db(now or datetime.now(UTC))
	names = frappe.db.sql_list(
		"""select name from `tabBooking` where status in %(holds)s and hold_expires_at < %(now)s
		order by hold_expires_at limit %(limit)s""",
		{"holds": logic.HOLDS, "now": now, "limit": BATCH},
	)
	if not names:
		return 0

	def work():
		with cells.unit_of_work():
			return cells.expire_locked(cells.lock_bookings(names), now)

	expired = cells.retry_deadlock(work)
	if len(names) == BATCH:
		frappe.enqueue(
			"foss_booking.booking_core.jobs.expire_holds",
			queue="short",
			job_id="foss_booking_expire_holds",
			deduplicate=True,
		)
	return len(expired)
