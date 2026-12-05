"""Holds made inside the CALLER's transaction (plan C7): the line of a Quotation or Sales Order and its Booking are saved
together or not at all. `service.book` cannot run in a document hook, because its unit of work commits and rolls back
(a clash would roll back the user's save); here every attempt runs under a savepoint and nothing is committed.

The staff rules apply, as for the "New booking" of a manager with the override: the interval is checked (step,
minimum, maximum of a rental), working hours and notice are not; the cell table is never skipped, so an overlap is
`SlotTaken`. Writes cells only through `cells`; it never waits for a cell (`innodb_lock_wait_timeout` 0 on the insert).

Known limits (accepted, the manager tries again):
- A cell inserted by another save that is still open counts as taken, also when that save later rolls back; and after a
  duplicate InnoDB keeps its shared next-key lock past `ROLLBACK TO SAVEPOINT`, so a free neighbouring period can be refused
  while the other save is open. Both are short false refusals.
- Several lines are atomic only through the caller: a request (or Data Import) rolls back the whole save when one line is
  refused; a script that catches the error and commits keeps the holds made before it.
- A Booking confirmed by its Sales Order gets no Event mirror and no contact link (those are for bookings of the public
  pages); the order and its calendar are the record.

Needs a site: covered by `tests/integration` (scenarios `oa` - `oe`).
"""

from datetime import datetime

import frappe

from foss_booking.booking_core import cells, logic
from foss_booking.booking_core import service as core
from foss_booking.booking_core.errors import (
	MSG_NO_RESOURCE,
	MSG_NOT_BOOKABLE,
	BookingError,
	Busy,
	Deadlock,
	SlotTaken,
)
from foss_booking.booking_core.loader import load_context
from foss_booking.engine.rental import MSG_NO_COLLECTIVE
from foss_booking.engine.tz import UTC
from foss_booking.rental import rates

SAVEPOINT = "foss_booking_hold"


def _ranked(ctx, resource):
	"""The units tried, in order: the one named, else every unit of the Offer (round robin order when it has one)."""
	names = [s.id for s in ctx.resources]
	if ctx.mode == logic.COLLECTIVE_MODE:
		return names
	if resource:
		if resource not in names:
			raise BookingError(MSG_NO_RESOURCE)
		return [resource]
	return core._ranked(ctx, names, None) if ctx.mode == "round_robin" else names


def hold_in_tx(offer, start, end, resource=None, name="", expires=None, extra=None, now=None):
	"""Hold `[start, end)` (aware datetimes) of the Offer as a "Pending confirmation" Booking with its cells, in the
	caller's transaction. `resource` is the unit asked for (None: the first free one), `name` the booker's name on the
	Booking, `expires` the naive UTC end of the hold (None: held until released), `extra` more Booking values (the
	links of the order line). Returns the Booking. A clash with every candidate is `SlotTaken`, a refused interval a
	`BookingError`; a deadlock (MariaDB rolled the whole transaction back) is `Busy`."""
	now = now or datetime.now(UTC)
	db_now = logic.to_db(now)
	core._check_span(offer, start, end, now, override=True)
	ctx = load_context(offer, logic.to_db(start), logic.to_db(end), db_now)
	if not ctx.resources:
		raise BookingError(MSG_NOT_BOOKABLE)
	minutes, priced = None, None
	if ctx.event.booking_mode == "Rental":
		if ctx.mode == logic.COLLECTIVE_MODE:
			raise BookingError(MSG_NO_COLLECTIVE)
		minutes = core._rental_minutes(ctx, start, end)
		priced = rates.price(ctx.event, minutes)
	ranked = _ranked(ctx, resource)
	plans = logic.attempt_plans(ctx.mode, ranked, {unit: ctx.capacity(unit) for unit in ranked})
	booker = {"name": name or "-", "email": "", "phone": "", "time_zone": "", "language": "", "notes": ""}
	state = (logic.PENDING_CONFIRMATION, expires)
	for plan in plans:
		win = core._window(ctx, plan, logic.to_db(start), minutes)
		try:  # the over-due holds on the range are expired first (a short lock wait, H1 - H3 of `cells`)
			with core._cap_errors(), cells.short_lock_wait():
				cells.expire_overlapping_holds(sorted({unit for unit, _seat in plan}), win[2], win[3], db_now)
		except frappe.QueryTimeoutError as exc:
			raise Busy from exc
		frappe.db.savepoint(SAVEPOINT)
		try:
			with core._cap_errors(), cells.short_lock_wait(0):
				doc, _token = core._insert_booking(
					ctx, plan, win, state, booker, [], "Order line", "Desk", priced, extra
				)
		except (SlotTaken, Busy):
			# taken, or being taken by a save not yet committed: never wait for it. A save that waited on a cell
			# could hold row locks of its own document that the other save needs (a deadlock MariaDB cannot
			# always see, seen on the dev bench with two parallel saves); the next unit or seat is tried instead
			frappe.db.rollback(save_point=SAVEPOINT)
			continue
		except Deadlock as exc:
			raise Busy from exc
		return doc
	raise SlotTaken


def release_in_tx(name, reason=""):
	"""Cancel a Booking of an order line and free its cells, in the caller's transaction, with no mail. A Booking that
	no longer holds anything (Expired, Cancelled, done) keeps its status. Returns True when it was cancelled."""
	locked = cells.lock_bookings([name])
	if name not in locked:
		return False
	cells.delete_cells([name])
	status = locked[name][0]
	if not logic.can_transition(status, logic.CANCELLED):
		return False
	doc = frappe.get_doc("Booking", name)
	doc.flags.via_core = True
	doc.flags.ignore_links = True  # a linked Event or Contact deleted meanwhile must not stop the release
	doc.status, doc.hold_expires_at, doc.owner_pending_since = logic.CANCELLED, None, None
	doc.cancelled_by, doc.cancel_reason = "Staff", reason
	doc.ics_sequence = (doc.ics_sequence or 0) + 1
	doc.save(ignore_permissions=True)
	return True
