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
		_announce_expired()  # also the ones another booking's step A expired first
		return 0

	def work():
		with cells.unit_of_work():
			return cells.expire_locked(cells.lock_bookings(names), now)

	expired = cells.retry_deadlock(work)
	_announce_expired()
	if len(names) == BATCH:
		frappe.enqueue(
			"foss_booking.booking_core.jobs.expire_holds",
			queue="short",
			job_id="foss_booking_expire_holds",
			deduplicate=True,
		)
	return len(expired)


def _announce_expired(limit=50):
	"""Tell the booker of each rental request that expired while it waited for the owner (`owner_pending_since` is still
	set on an Expired booking), then clear the marker. One indexed query when there is nothing to tell."""
	from foss_booking.notify import send

	for name in frappe.db.sql_list(
		"select name from `tabBooking` where status = %(status)s and owner_pending_since is not null limit %(limit)s",
		{"status": logic.EXPIRED, "limit": limit},
	):
		send.after_expired(name)
		frappe.db.set_value("Booking", name, "owner_pending_since", None, update_modified=False)
		frappe.db.commit()
