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
	rows = frappe.db.sql(
		"""(select name, 0 from `tabBooking` where status in %(holds)s and hold_expires_at < %(now)s
		order by hold_expires_at limit %(limit)s)
		union all
		(select name, 1 from `tabBooking` where status = %(expired)s and owner_pending_since is not null
		limit %(limit)s)""",  # ONE statement: the holds that are over, and the expired requests nobody was told about
		{"holds": logic.HOLDS, "expired": logic.EXPIRED, "now": now, "limit": BATCH},
	)
	names = [name for name, told in rows if not told]
	untold = [name for name, told in rows if told]  # another booking's step A expired them first
	if not names:
		_announce(untold)
		_requeue_if_full(untold)
		return 0

	def work():
		with cells.unit_of_work():
			return cells.expire_locked(cells.lock_bookings(names), now)

	expired = cells.retry_deadlock(work)
	_announce(
		untold
		+ frappe.db.sql_list(
			"select name from `tabBooking` where name in %(names)s and owner_pending_since is not null",
			{"names": tuple(expired or [""])},
		)
	)
	_requeue_if_full(names)
	return len(expired)


def _requeue_if_full(names):
	"""A full batch queues the next run (more may be waiting)."""
	if len(names) == BATCH:
		frappe.enqueue(
			"foss_booking.booking_core.jobs.expire_holds",
			queue="short",
			job_id="foss_booking_expire_holds",
			deduplicate=True,
		)


def _announce(names):
	"""Tell the booker of each rental request that expired while it waited for the owner, ONCE: the marker
	(`owner_pending_since`, still set on an Expired booking) is claimed first with one UPDATE, and only the run whose
	UPDATE changed the row sends the mail; two overlapping runs cannot both send. When queueing the mail raises, the
	marker is put back so the next run tries again."""
	from foss_booking.notify import send

	for name in names:
		since = frappe.db.get_value("Booking", name, "owner_pending_since")
		frappe.db.sql(
			"update `tabBooking` set owner_pending_since = null where name = %s and owner_pending_since is not null",
			(name,),
		)
		claimed = frappe.db.sql("select row_count()")[0][0]
		frappe.db.commit()
		if not claimed:
			continue
		try:
			send.after_expired(name)
		except Exception:  # noqa: BLE001 - put the marker back so that the next run retries
			frappe.db.rollback()
			frappe.db.set_value("Booking", name, "owner_pending_since", since, update_modified=False)
			frappe.db.commit()
			frappe.log_error(title="Booking: expiry mail failed", message=frappe.get_traceback())
