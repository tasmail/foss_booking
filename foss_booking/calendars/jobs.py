"""The scheduler job `refresh_calendars` (plan 2.3, 3.2). Needs a site: covered by `tests/integration`.

Early exit when the app is off or no connection is due (one indexed query). A run takes at most `BATCH` connections
and stops after `BUDGET_SECONDS`; it queues the next run only when work is left. Each connection waits `cache_minutes`
plus jitter after a success and doubles that after every error in a row (`calendars.schedule`).
"""

import time
from datetime import datetime

import frappe

from foss_booking.booking_core import logic
from foss_booking.calendars import connections
from foss_booking.engine.tz import UTC

BATCH = 50
BUDGET_SECONDS = 150


def due_connections(now, limit=None):
	"""The names of the connections to fetch: an enabled ICS feed that a specialist uses for busy time and whose
	`next_refresh_at` has come (never fetched counts as due), the oldest first."""
	limit = limit or BATCH
	return frappe.db.sql_list(
		"""select c.name from `tabBooking Calendar Connection` c
		where c.provider = %(ics)s and c.status != %(off)s and (c.next_refresh_at is null or c.next_refresh_at <= %(now)s)
		and exists (select 1 from `tabBooking Specialist Connection` sc
			where sc.connection = c.name and sc.use_for_busy = 1 and sc.parenttype = 'Booking Specialist')
		order by c.next_refresh_at limit %(limit)s""",
		{"ics": connections.ICS, "off": connections.DISABLED, "now": now, "limit": limit},
	)


def refresh_calendars(now=None):
	"""Fetch the connections that are due; returns how many were fetched."""
	if not frappe.db.get_single_value("Booking Settings", "enabled"):
		return 0
	instant = now or datetime.now(UTC)
	names = due_connections(logic.to_db(instant))
	if not names:
		return 0
	started, done = time.monotonic(), 0
	for name in names:
		if time.monotonic() - started > BUDGET_SECONDS:
			break
		if connections.refresh(name, now=now) not in ("locked", "off"):
			done += 1
	if len(names) == BATCH or time.monotonic() - started > BUDGET_SECONDS:  # more may be due
		frappe.enqueue(
			"foss_booking.calendars.jobs.refresh_calendars",
			queue="long",
			job_id="foss_booking_refresh_calendars",
			deduplicate=True,
		)
	return done
