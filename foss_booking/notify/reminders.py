"""The scheduler job `send_reminders` (plan 5): a reminder to the booker of a Confirmed booking at each offset of
`Booking Settings.reminder_offsets` before its start. Needs a site: covered by `tests/integration`.

Exactly once, also with several workers: the `Booking Reminder Log` row (unique on booking, offset and start, see
`booking_core.cells.ensure_schema`) is inserted and committed FIRST and the mail is queued only by the worker whose
insert succeeded. So a failed mail is not retried (at most once, the booking is flagged `mail_failed`). A booking that
was moved has a new start and so a new key: it is reminded for the new time. A booking made closer to its start than
the offset gets no reminder for that offset.
"""

import uuid
from datetime import datetime, timedelta

import frappe

from foss_booking.booking_core import logic
from foss_booking.engine.tz import UTC
from foss_booking.notify import content, send

BATCH = 200  # reminders claimed per offset and run; a full batch queues the next run


def _claim(name, offset, start, now):
	"""Insert the log row and commit; False when another worker has it already (the unique key refused)."""
	stamp = frappe.utils.now()
	try:
		frappe.db.sql(
			"""insert into `tabBooking Reminder Log` (name, creation, modified, modified_by, owner, docstatus, idx,
			booking, offset_minutes, start_utc, sent_at) values (%s, %s, %s, 'Administrator', 'Administrator', 0, 0,
			%s, %s, %s, %s)""",
			(uuid.uuid4().hex[:10], stamp, stamp, name, offset, start, now),
		)
		frappe.db.commit()
		return True
	except Exception as exc:
		frappe.db.rollback()
		if logic.classify_db_error(exc) == logic.DUPLICATE:
			return False
		raise


def _due(offset, now):
	low, high = content.reminder_range(now, offset)
	return frappe.db.sql(
		"""select b.name, b.start_utc from `tabBooking` b
		left join `tabBooking Reminder Log` l on l.booking = b.name and l.offset_minutes = %(offset)s
			and l.start_utc = b.start_utc
		where b.status = 'Confirmed' and b.start_utc > %(low)s and b.start_utc <= %(high)s
			and (b.created_utc is null or b.created_utc <= date_sub(b.start_utc, interval %(offset)s minute)) and l.name is null
		order by b.start_utc limit %(limit)s""",
		{"offset": offset, "low": low, "high": high, "limit": BATCH},
	)


def send_reminders(now=None):
	"""Send the reminders that are due; returns how many were queued. `now` is an aware datetime (tests).

	Exits at once when the app is off, no offset is set, or ONE indexed count (`status, start_utc`) finds no Confirmed
	booking that starts inside the largest offset."""
	settings = frappe.get_cached_doc("Booking Settings")
	if not settings.enabled:
		return 0
	offsets = sorted(
		{row.minutes_before for row in settings.reminder_offsets if (row.minutes_before or 0) > 0}
	)
	if not offsets:
		return 0
	now = logic.to_db(now or datetime.now(UTC))
	(ahead,) = frappe.db.sql(
		"select count(*) from `tabBooking` where status = 'Confirmed' and start_utc > %s and start_utc <= %s",
		(now, now + timedelta(minutes=offsets[-1])),
	)[0]
	if not ahead:
		return 0
	queued, more = 0, False
	for offset in offsets:
		rows = _due(offset, now)
		more = more or len(rows) == BATCH
		for name, start in rows:
			if not _claim(name, offset, start, now):
				continue
			current = frappe.db.get_value("Booking", name, ["status", "start_utc"])
			if (
				current and current[0] == logic.CONFIRMED and current[1] == start
			):  # not cancelled or moved meanwhile
				queued += 1 if send.notify(name, "reminder") else 0
	if more:
		frappe.enqueue(
			"foss_booking.notify.reminders.send_reminders",
			queue="short",
			job_id="foss_booking_send_reminders",
			deduplicate=True,
		)
	return queued
