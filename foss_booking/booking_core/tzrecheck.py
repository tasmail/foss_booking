"""The daily job `recheck_future_bookings` (plan 2.2, 2.3): a booking stores the wall-clock intent (`start_local` in
`schedule_zone` with its UTC offset) next to its UTC instant. When the tz database changes a zone's rules (a government
moves or drops summer time), a future booking's wall-clock time would mean another instant. This job derives the
instant again (`logic.derive_instant`); when it differs from the stored one the booking becomes `Needs attention` with
`attention_reason = tz_rules`, keeps its cells and its stored time, and the owner is mailed. Nothing is ever moved
silently. Confirmed bookings are checked; an open hold ends by itself. Needs a site: covered by `tests/integration`.
"""

from datetime import datetime

import frappe

from foss_booking.booking_core import cells, logic
from foss_booking.engine.tz import UTC
from foss_booking.notify import send as notify

BATCH = 200
MAX_BATCHES = 25


def _flag(name):
	"""Mark one booking, under its row lock; returns whether it was still Confirmed."""
	with cells.unit_of_work():
		cells.lock_bookings([name])
		doc = frappe.get_doc("Booking", name, for_update=True)
		doc.flags.via_core = True
		if doc.status != logic.CONFIRMED:
			return False
		logic.check_transition(doc.status, logic.NEEDS_ATTENTION)
		doc.status, doc.attention_reason = logic.NEEDS_ATTENTION, logic.TZ_RULES
		doc.save(ignore_permissions=True)
	return True


def recheck_future_bookings(now=None):
	"""Returns how many bookings were flagged. Exits at once when the app is off or no future Confirmed booking exists
	(the `(status, start_utc)` index); at most `MAX_BATCHES` batches of `BATCH` per run, the next run queued when more are left."""
	if not frappe.db.get_single_value("Booking Settings", "enabled"):
		return 0
	db_now = logic.to_db(now or datetime.now(UTC))
	if not frappe.db.exists("Booking", {"status": logic.CONFIRMED, "start_utc": [">", db_now]}):
		return 0
	flagged, last, rows = 0, "", []
	for _batch in range(MAX_BATCHES):
		rows = frappe.db.sql(
			"""select name, schedule_zone, start_local, start_utc_offset_minutes, start_utc from `tabBooking`
			where status = %s and start_utc > %s and name > %s order by name limit %s""",
			(logic.CONFIRMED, db_now, last, BATCH),
			as_dict=True,
		)
		for row in rows:
			last = row.name
			if not (row.schedule_zone and row.start_local) or row.start_utc_offset_minutes is None:
				continue  # a booking made before the intent was stored
			derived = logic.derive_instant(
				row.schedule_zone, frappe.utils.get_datetime(row.start_local), row.start_utc_offset_minutes
			)
			if derived != frappe.utils.get_datetime(row.start_utc) and _flag(row.name):
				flagged += 1
				notify.notify(row.name, "attention")
		if len(rows) < BATCH:
			return flagged
	frappe.enqueue(
		"foss_booking.booking_core.tzrecheck.recheck_future_bookings",
		queue="long",
		job_id="foss_booking_recheck_future_bookings",
		deduplicate=True,
	)
	return flagged
