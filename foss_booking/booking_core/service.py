"""Booking operations (plan 2.3): free slots, `book`, `activate_booking`, `approve_booking`, `cancel_booking`,
`reschedule_booking`, `mark_done`, tokens. Writes cells only through `cells`. Needs a site: covered by
`tests/integration`.

Statuses change only through `logic.check_transition`; a Booking is saved with `ignore_permissions` because the
callers (guests, specialists) have no write right on its fields; who may call is decided by the caller. After a
commit that makes a booking Confirmed, `erp.finalize_confirmation` links ERPNext (guarded, never loses the booking).
"""

import json
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta

import frappe
from frappe.utils import get_datetime

from foss_booking.booking_core import cells, erp, logic, order
from foss_booking.booking_core.errors import (
	MSG_DECISION_EXPIRED,
	MSG_NO_APPROVAL,
	MSG_NO_SPECIALIST,
	MSG_NOT_BOOKABLE,
	MSG_NOT_CHANGEABLE,
	MSG_NOT_STARTED,
	MSG_QUESTION_REQUIRED,
	MSG_RENTAL_BUSY,
	MSG_TIME,
	BookingError,
	HoldEnded,
	SlotTaken,
)
from foss_booking.booking_core.loader import last_booked, load_context
from foss_booking.booking_core.payload import webhook_payload
from foss_booking.calendars import connections
from foss_booking.engine import get_slots, hash_token, issue_token, rental, resolve_zone, verify_token
from foss_booking.engine.rental import (
	CAP_DAYS,
	MSG_CAP,
	MSG_END_FOR_APPOINTMENT,
	MSG_END_REQUIRED,
	MSG_NO_COLLECTIVE,
)
from foss_booking.engine.tokens import new_public_id
from foss_booking.engine.tz import UTC, load_zone
from foss_booking.notify import send as notify
from foss_booking.rental import rates

RESCHEDULABLE = (logic.PENDING_CONFIRMATION, logic.CONFIRMED, logic.NEEDS_ATTENTION)
NO_TOKEN_HASH = hash_token("no booking")  # compared when the booking is unknown, so the work is the same


def _aware(value=None):
	"""An aware UTC datetime from an aware datetime, an ISO string, or now; bad input is a `BookingError`."""
	return datetime.now(UTC) if value is None else logic.parse_instant(value)


def _iso(value):
	return value.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- free slots --------------------------------------------------------------------------------------------------


def get_free_slots(event_type, range_start, range_end, visitor_zone=None, specialist=None, now=None):
	"""The offered slots of a service with start in `[range_start, range_end)` (aware datetimes or ISO strings), as
	`[{"start_utc", "start_visitor", "specialists", "seats_left"}]`. The engine is fed from the database: schedules,
	time off, closed days, active bookings, live holds and busy intervals. `specialist` picks one of a "Customer
	chooses" service; `visitor_zone` (IANA; an unknown one falls back to the business zone) adds the local time."""
	now, start, end = _aware(now), _aware(range_start), _aware(range_end)
	ctx = load_context(event_type, logic.to_db(start), logic.to_db(end), logic.to_db(now))
	people = [s for s in ctx.specialists if ctx.mode != "single" or specialist in (None, "", s.id)]
	visitor = resolve_zone(visitor_zone, ctx.zone)
	return [
		{
			"start_utc": _iso(slot.start),
			"start_visitor": slot.start.astimezone(visitor).strftime("%Y-%m-%d %H:%M"),
			"specialists": list(slot.specialists),
			"seats_left": slot.seats_left,
		}
		for slot in get_slots(ctx.rules, people, ctx.mode, now, start, end, ctx.zone)
	]


# --- booking -----------------------------------------------------------------------------------------------------


def _offered(ctx, start, now, chosen):
	"""The specialists the engine offers for exactly this start (the re-check of `book`), or `SlotTaken`."""
	for slot in get_slots(
		ctx.rules, ctx.specialists, ctx.mode, now, start, start + timedelta(minutes=1), ctx.zone
	):
		if slot.start == start and (ctx.mode != "single" or slot.specialists == (chosen,)):
			return list(slot.specialists)
	raise SlotTaken


def _offered_rental(ctx, start, end, now, chosen):
	"""The units that can take the rental `[start, end)`: the engine on a round-the-clock clone plus the endpoint rule
	(`engine/rental.py`), the same answer a rental booking gets. `SlotTaken` when none (or not the chosen one)."""
	free = list(rental.free_units(ctx.rules, ctx.specialists, now, start, end, ctx.zone))
	if ctx.mode == "single":
		if chosen in free:
			return [chosen]
		raise SlotTaken
	if free:
		return free
	raise SlotTaken


def _recheck_feeds(ctx, candidates, start, chosen, now, minutes=None):
	"""The final re-check of plan 2.3: the specialists that have a live calendar feed are asked again (short timeout,
	no lock held: the reads before this one ended their snapshot and nothing is written yet). Returns the candidates
	that are still free; a "Customer chooses" service whose specialist is busy, a collective service with one busy member, or
	no candidate left is `SlotTaken`."""
	windows = {}
	for name in candidates:
		before, after = ctx.buffers(name)
		windows[name] = logic.window(
			logic.to_db(start), minutes or ctx.event.duration_minutes, before, after
		)[2:]
	busy = connections.unavailable(windows, now)
	frappe.db.commit()  # a fresh snapshot after the HTTP wait
	if not busy:
		return candidates
	if ctx.mode in ("single", logic.COLLECTIVE_MODE):
		raise SlotTaken
	free = [name for name in candidates if name not in busy]
	if not free:
		raise SlotTaken
	return free


def _chosen(ctx, specialist):
	"""The specialist of a "Customer chooses" service: the one named, or the only one the service has."""
	names = [s.id for s in ctx.specialists]
	if specialist in names:
		return specialist
	if not specialist and len(names) == 1:
		return names[0]
	raise BookingError(MSG_NO_SPECIALIST)


def _ranked(ctx, candidates, chosen):
	"""Candidates in the order they are tried: the chosen one, the round robin order, or the whole team."""
	if ctx.mode == "single":
		return [chosen]
	if ctx.mode == "round_robin":
		order = {s.id: s.sort_order for s in ctx.specialists}
		return logic.rank_candidates(candidates, last_booked(ctx.event.name, candidates), order)
	return [s.id for s in ctx.specialists]


def _window(ctx, plan, start, minutes=None):
	"""`(start, end, blocked_start, blocked_end)` of the plan: the buffers of the participants, the widest of each.
	`minutes` is the length of the booking when it is not the duration of the service (a rental keeps its own)."""
	before = max(ctx.buffers(name)[0] for name, _seat in plan)
	after = max(ctx.buffers(name)[1] for name, _seat in plan)
	return logic.window(start, minutes or ctx.event.duration_minutes, before, after)


def _answers(event, given):
	"""The answer rows (label snapshot and value) of the questions of the service; a required one must be answered."""
	values = logic.clean_answers(given)
	rows = []
	for row in event.questions:
		question = frappe.get_cached_doc("Booking Question", row.question)
		value = values.get(row.question, "")
		if (row.required or question.required) and value in ("", "0"):
			raise BookingError(MSG_QUESTION_REQUIRED, question=question.label)
		if value:
			rows.append({"question": row.question, "label": question.label, "value": value})
	return rows


def _salt():
	from frappe.utils.password import get_encryption_key

	return get_encryption_key()


def _check_email_limits(settings, booker, now):
	"""The per-address limits of Booking Settings: bookings made in the last day and bookings still open."""
	day = frappe.db.count(
		"Booking",
		{
			"booker_email_hash": booker["email_hash"],
			"creation": [">=", frappe.utils.add_to_date(None, days=-1)],
		},
	)
	open_now = frappe.db.count(
		"Booking",
		{"booker_email_hash": booker["email_hash"], "status": ["in", logic.ACTIVE], "end_utc": [">", now]},
	)
	logic.check_email_limits(
		day, open_now, settings.max_bookings_per_email_per_day, settings.max_open_bookings_per_email
	)


def _decision_hours(settings):
	"""The hours the owner has to decide on a rental request (`Booking Settings.owner_decision_hours`, 48 when never
	set, 0 = no deadline)."""
	hours = settings.owner_decision_hours
	return 48 if hours is None else hours


def _price_snapshot(event, priced=None):
	"""The price on the booking: the price of an appointment; a rental has the total of its hours (`priced`, none
	when the service has no rate)."""
	if event.booking_mode == "Rental":
		return priced.quote.net if priced else None
	return event.price


@contextmanager
def _cap_errors():
	"""A booking whose blocked range (a long rental with the buffers of the specialist's row) is more cells than one
	statement takes is a translated refusal, never a bare `ValueError`."""
	try:
		yield
	except logic.CellCapError as error:
		raise BookingError(MSG_CAP, days=CAP_DAYS) from error


def _insert_booking(ctx, plan, win, state, booker, answers, source, through, priced=None):
	"""Step B: the Booking row, then ALL its cells in one multi-row insert, in the caller's transaction."""
	event = ctx.event
	issued = issue_token()
	location = event.video_link if event.location_type == "Video link" else event.location_text
	values = logic.booking_values(
		event={"name": event.name, "location": location, "mode": ctx.mode},
		participants=plan,
		start=win[0],
		end=win[1],
		blocked=(win[2], win[3]),
		zone=ctx.zones[plan[0][0]],
		state=state,
		public_id=new_public_id(),
		token_hash=issued.token_hash,
		booker=booker,
		host=frappe.local.site,
		source=source,
		through=through,
		answers=answers,
		price=_price_snapshot(event, priced),
		currency=(priced.currency if priced else event.currency) or None,
		rental=priced.quote if priced else None,
		consent_at=logic.to_db(datetime.now(UTC)),
		owner_pending_since=ctx.owner_pending_since,
	)
	doc = frappe.get_doc(values)
	doc.flags.via_core = True
	doc.insert(ignore_permissions=True)
	cells.insert_cells(doc.name, plan, win[2], win[3])
	return doc, issued.token


def _rental_minutes(ctx, start, end):
	"""The real elapsed minutes of a rental `[start, end)` after the ONE shared check of `engine/rental.py` (step grid,
	minimum, maximum, wall times that exist): the same rule the Desk form uses. A refusal is a `BookingError`."""
	if end is None:
		raise BookingError(MSG_END_REQUIRED)
	zone = load_zone(ctx.zone)
	local_start, local_end = start.astimezone(zone), end.astimezone(zone)
	try:
		interval = rental.check_interval(
			zone,
			local_start.replace(tzinfo=None),
			local_end.replace(tzinfo=None),
			ctx.event.rental_min_hours or 1,
			ctx.event.rental_max_hours,
			ctx.event.slot_step_minutes,
			start_second=bool(local_start.fold),
			end_second=bool(local_end.fold),
		)
	except rental.RentalError as error:
		raise BookingError(error.template, **error.params) from error
	if (interval.start, interval.end) != (start, end):
		raise BookingError(MSG_TIME)
	return interval.minutes


def _check_span(event_type, start, end, now, override=False):
	"""The cheap limits of a rental interval (`rental.check_span`) BEFORE the service is loaded: a span of a century, a
	past start or one beyond the horizon never costs a read of the bookings. The horizon is the loosest of the product and
	its specialists' overrides, so a valid interval is never refused early; a staff `override` keeps only the structural
	limits (the end after the start, the longest rental). A refusal is a `BookingError`."""
	zone = frappe.get_cached_doc("Booking Settings").business_time_zone
	if not zone:
		return  # the loader says so
	fields = frappe.db.get_value(
		"Booking Event Type", event_type, ["rental_max_hours", "horizon_days"], as_dict=True
	)
	if not fields:
		return
	rows = frappe.get_all(
		"Booking Event Type Specialist",
		filters={"parent": event_type, "parenttype": "Booking Event Type"},
		pluck="horizon_days",
	)
	try:
		rental.check_span(
			start,
			end,
			now,
			zone,
			fields.rental_max_hours,
			rental.loosest_horizon(fields.horizon_days, rows),
			structural=override,
		)
	except rental.RentalError as error:
		raise BookingError(error.template, **error.params) from error


def _check_product_requests(event, settings, now):
	"""A rental service takes only so many open requests at once (not yet decided by the owner, and a hold that has run
	out does not count): the limit of Booking Settings (default 20, 0 = none). It is a soft cap: two requests that arrive
	together may both pass, no lock is held."""
	limit = settings.rental_open_requests_per_product
	if not limit:
		return
	(open_now,) = frappe.db.sql(
		"""select count(*) from `tabBooking` where event_type = %(event)s and status in %(holds)s
		and end_utc > %(now)s and (hold_expires_at is null or hold_expires_at >= %(now)s)""",
		{"event": event.name, "holds": logic.HOLDS, "now": now},
	)[0]
	if open_now >= limit:
		raise BookingError(MSG_RENTAL_BUSY)


def rental_quote(event_type, start, end, now=None):
	"""What a rental interval would be, for the form, without booking: `{"minutes", "free"}`. The interval is checked
	by the same rule as `book` (a refusal is a `BookingError`); `free` says whether a unit can take it now. Reads only."""
	now, start, end = _aware(now), _aware(start), _aware(end)
	db_now = logic.to_db(now)
	_check_span(event_type, start, end, now)
	ctx = load_context(event_type, logic.to_db(start), logic.to_db(end), db_now)
	if ctx.event.booking_mode != "Rental":
		raise BookingError(MSG_END_FOR_APPOINTMENT)
	minutes = _rental_minutes(ctx, start, end)
	free = bool(ctx.specialists) and bool(
		rental.free_units(ctx.rules, ctx.specialists, now, start, end, ctx.zone)
	)
	return {"minutes": minutes, "free": free}


def _book_once(event_type, start, booker, specialist, answers, source, through, override, now, end=None):
	db_now, db_start = logic.to_db(now), logic.to_db(start)
	is_rental = frappe.db.get_value("Booking Event Type", event_type, "booking_mode") == "Rental"
	if end is not None and not is_rental:
		raise BookingError(MSG_END_FOR_APPOINTMENT)
	if is_rental and end is not None:
		_check_span(event_type, start, end, now, override)
	ctx = load_context(event_type, db_start, logic.to_db(end) if is_rental and end else db_start, db_now)
	event, settings = ctx.event, ctx.settings
	if not ctx.specialists or not (event.is_published or override):
		raise BookingError(MSG_NOT_BOOKABLE)
	minutes, priced = None, None
	if is_rental:
		if ctx.mode == logic.COLLECTIVE_MODE:
			raise BookingError(MSG_NO_COLLECTIVE)
		minutes = _rental_minutes(ctx, start, end)
		priced = rates.price(event, minutes)  # the price of the request, written on the Booking
		if not override:
			_check_product_requests(ctx.event, settings, db_now)
	chosen = _chosen(ctx, specialist) if ctx.mode == "single" else None
	if override:
		candidates = [s.id for s in ctx.specialists]
	elif is_rental:
		candidates = _recheck_feeds(
			ctx, _offered_rental(ctx, start, end, now, chosen), start, chosen, now, minutes
		)
	else:
		candidates = _recheck_feeds(ctx, _offered(ctx, start, now, chosen), start, chosen, now)
	rows = _answers(event, answers)
	state = logic.initial_state(
		through,
		settings.confirm_by_email,
		is_rental or event.confirm_mode == "Owner approves",  # a rental is always approved by the owner
		db_now,
		settings.email_confirmation_hold_minutes or 15,
	)
	waits_at_once = state == (logic.PENDING_CONFIRMATION, None)  # no e-mail step: it waits for the owner now
	if is_rental and waits_at_once:
		deadline = logic.owner_deadline(db_now, _decision_hours(settings))
		if deadline:
			state, ctx.owner_pending_since = (logic.PENDING_CONFIRMATION, deadline), db_now
	ranked = _ranked(ctx, candidates, chosen)
	plans = logic.attempt_plans(ctx.mode, ranked, {name: ctx.capacity(name) for name in ranked})
	need_email = not override and (
		settings.max_bookings_per_email_per_day or settings.max_open_bookings_per_email
	)
	with cells.named_lock(f"fbe:{booker['email_hash'][:48]}") if need_email else nullcontext():
		if need_email:
			frappe.db.commit()  # a fresh snapshot: what the last holder of the lock committed is seen
			_check_email_limits(settings, booker, db_now)
		with _cap_errors():
			return _write(
				ctx,
				plans,
				db_start,
				db_now,
				state,
				booker,
				rows,
				source,
				through,
				override,
				start,
				minutes,
				priced,
			)


def _recount_daily(ctx, plan, start, now):
	"""Under the lock of the specialists' rows: the daily limit again, with what racing requests have committed."""
	limited = [name for name in sorted({n for n, _ in plan}) if ctx.daily_limit(name)]
	cells.lock_specialists(limited)
	for name in limited:
		low, high = logic.local_day_range(ctx.zones[name], start)
		(taken,) = frappe.db.sql(
			"""select count(*) from `tabBooking` b
			where b.start_utc >= %(low)s and b.start_utc < %(high)s
			and (b.status = 'Confirmed' or (b.status in %(holds)s
				and (b.hold_expires_at is null or b.hold_expires_at >= %(now)s)))
			and (b.specialist = %(name)s or exists (select 1 from `tabBooking Specialist Row` r
				where r.parent = b.name and r.specialist = %(name)s))""",
			{"low": low, "high": high, "now": now, "holds": logic.HOLDS, "name": name},
		)[0]
		if taken >= ctx.daily_limit(name):
			raise SlotTaken


def _write(
	ctx,
	plans,
	db_start,
	db_now,
	state,
	booker,
	rows,
	source,
	through,
	override,
	start,
	minutes=None,
	priced=None,
):
	stepped = None
	for plan in plans:
		win = _window(ctx, plan, db_start, minutes)
		step = (tuple(sorted({name for name, _ in plan})), win)
		if step != stepped:  # STEP A: a short transaction of its own, committed before step B
			with cells.unit_of_work():
				cells.expire_overlapping_holds(step[0], win[2], win[3], db_now)
			stepped = step
		try:
			with cells.unit_of_work():  # STEP B
				if not override and not minutes:  # a rental has no daily limit
					_recount_daily(ctx, plan, start, db_now)
				doc, token = _insert_booking(ctx, plan, win, state, booker, rows, source, through, priced)
		except SlotTaken:
			continue  # the next seat, the next candidate; nothing of this attempt remains
		return {
			"name": doc.name,
			"public_id": doc.public_id,
			"status": doc.status,
			"hold_expires_at": doc.hold_expires_at,
			"token": token,  # shown once: only its hash is stored
		}
	raise SlotTaken


def book(
	event_type,
	start,
	booker,
	specialist=None,
	answers=None,
	source="Page",
	through="Public",
	override=False,
	now=None,
	end=None,
):
	"""Book `start` (an aware datetime or ISO string) of a service. `booker`: `{"name", "email", "phone",
	"time_zone", "language", "notes"}`; `answers`: `[{"question", "value"}]`. Returns `{"name", "public_id",
	"status", "hold_expires_at", "token"}`; the plain token is returned only here.

	The flow of plan 2.3: validate and re-check the slot with the engine (no lock held), then step A (expire the
	over-due holds on the range, committed at once) and step B (the Booking row and its cells in one multi-row insert).
	A clash on the cell table is `SlotTaken` (409) after an explicit rollback, a lock wait timeout or a second
	deadlock `Busy` (503). Round robin tries the next candidate after a clash, every specialist tries the seats
	1..capacity. A rental (`booking_mode` Rental) takes `end` too: the interval is checked by `engine/rental.py` and the
	cells cover the whole span; it is always approved by the owner. `override` (staff only, the caller checks the role) skips the engine check: minimum notice, working
	hours and the daily limit; the cell table is never skipped."""
	if frappe.db.transaction_writes:
		raise RuntimeError("book() must start a request with no earlier writes: step A commits")
	now, start = _aware(now), _aware(start)
	booker = logic.check_booker(booker)
	booker["email_hash"] = logic.email_hash(booker["email"], _salt())
	result = cells.retry_deadlock(
		_book_once,
		event_type,
		start,
		booker,
		specialist,
		answers,
		source,
		through,
		override,
		now,
		_aware(end) if end else None,
	)
	if result["status"] == logic.CONFIRMED:
		erp.finalize_confirmation(result["name"])
	notify.after_book(result)  # after the commit; never raises
	return result


# --- reading a booking -------------------------------------------------------------------------------------------


def participants(name):
	"""`[(specialist, seat)]` of a booking: its participant rows (collective), else its main specialist."""
	rows = frappe.get_all(
		"Booking Specialist Row",
		filters={"parent": name},
		fields=["specialist", "seat"],
		order_by="idx",
		parent_doctype="Booking",
	)
	if rows:
		return [(row.specialist, row.seat or 1) for row in rows]
	specialist, seat = frappe.db.get_value("Booking", name, ["specialist", "seat"])
	return [(specialist, seat or 1)]


def _locked(name):
	"""The Booking, locked (`select ... for update`): every change starts here."""
	doc = frappe.get_doc("Booking", name, for_update=True)
	doc.flags.via_core = True  # the core may change what a Desk user may not edit (Booking.validate)
	return doc


def _result(doc, changed=True):
	return {"name": doc.name, "status": doc.status, "changed": changed}


# --- confirm, approve --------------------------------------------------------------------------------------------


def _activate_locked(name, paid, now):
	row = frappe.db.get_value(
		"Booking", name, ["event_type", "blocked_start_utc", "blocked_end_utc"], as_dict=True
	)
	if not row:
		raise frappe.DoesNotExistError(name)
	people = participants(name)
	_, own = cells.expire_overlapping_holds(
		sorted({s for s, _ in people}),
		get_datetime(row.blocked_start_utc),
		get_datetime(row.blocked_end_utc),
		now,
		name,
	)
	if own is None:
		raise frappe.DoesNotExistError(name)
	status, hold = own
	doc = _locked(name)
	if paid:
		if status == logic.CANCELLED:  # staff cancelled it: the payment can only be refunded
			return _attention(doc)
		if status in (logic.CONFIRMED, logic.NEEDS_ATTENTION):
			return _result(doc, False)
	elif status == logic.CONFIRMED or logic.awaits_owner(status, hold, doc.owner_pending_since):
		return _result(doc, False)  # a repeated confirmation; or already confirmed and waiting for approval
	elif status not in logic.HOLDS:
		raise HoldEnded
	mode, confirm_mode = frappe.db.get_value(
		"Booking Event Type", row.event_type, ["booking_mode", "confirm_mode"]
	)
	waits_for_owner = (confirm_mode == "Owner approves" or mode == "Rental") and not paid
	if not waits_for_owner:
		logic.check_transition(status, logic.CONFIRMED)
	cells.delete_cells([name])
	cells.insert_cells(name, people, get_datetime(doc.blocked_start_utc), get_datetime(doc.blocked_end_utc))
	if waits_for_owner:
		# the e-mail is confirmed; the owner decides. A rental has a deadline (the hold stays, as a deadline, and the
		# marker says the e-mail is confirmed); anything else waits without an expiry
		deadline = logic.owner_deadline(now, _decision_hours(frappe.get_cached_doc("Booking Settings")))
		if mode == "Rental" and deadline:
			doc.hold_expires_at, doc.owner_pending_since = deadline, now
		else:
			doc.hold_expires_at = None
	else:
		doc.status, doc.hold_expires_at = logic.CONFIRMED, None
	doc.save(ignore_permissions=True)
	return _result(doc)


def _attention(doc):
	"""Late payment: the slot belongs to someone else, so no cells; staff refund or offer a new time."""
	logic.check_transition(doc.status, logic.NEEDS_ATTENTION)
	cells.delete_cells([doc.name])
	doc.status, doc.attention_reason, doc.hold_expires_at = logic.NEEDS_ATTENTION, logic.LATE_PAYMENT, None
	doc.save(ignore_permissions=True)
	return _result(doc)


def _activation_failed(name, paid):
	"""After a clash with a LIVE booking (the transaction was rolled back): the booker chooses again (Expired) or the
	payment needs a human (Needs attention, no cells)."""
	with cells.unit_of_work():
		cells.lock_bookings([name])
		doc = _locked(name)
		if paid:
			if doc.status not in (logic.CONFIRMED, logic.NEEDS_ATTENTION):
				return _attention(doc)
		elif doc.status in logic.HOLDS:
			cells.delete_cells([name])
			doc.status, doc.hold_expires_at = logic.EXPIRED, None
			doc.save(ignore_permissions=True)
		return _result(doc, False)


def _activate(name, paid, now):
	try:
		with cells.unit_of_work():
			return _activate_locked(name, paid, now)
	except HoldEnded:
		raise
	except SlotTaken:
		result = _activation_failed(name, paid)
		if not paid:
			raise HoldEnded from None
		return result


def activate_booking(name, paid=False, now=None, token=None):
	"""Confirm a booking, also after its hold ended (plan 2.3), in ONE transaction: expire the foreign over-due holds
	on its range (H1 - H3), delete its own cells, write them again, then set the status. A clash with a live booking
	rolls back and takes the failure rule.

	`paid=False` is the e-mail confirmation: a hold status confirms (or waits for the owner's approval), a repeated
	call is a no-op, an Expired booking is `HoldEnded` ("choose again"). `paid=True` is a payment: it never refuses by
	status; a free slot gives Confirmed, a taken slot (or a booking cancelled by staff) gives Needs attention with
	`attention_reason = late_payment` and no cells. Returns `{"name", "status", "changed"}`. `token` is the plain
	token the booker presented (the link of the mail): it goes into the confirmation mail to him, nowhere else."""
	result = cells.retry_deadlock(_activate, name, paid, logic.to_db(_aware(now)))
	if result["changed"] and result["status"] == logic.CONFIRMED:
		erp.finalize_confirmation(name)
	if result["changed"]:
		notify.after_status(name, result["status"], token)
	return result


def _order_due(name):
	"""A Confirmed rental of a service with an Item whose draft Sales Order is not there (it failed): approving again
	retries it."""
	row = frappe.db.get_value(
		"Booking",
		name,
		["event_type", "sales_order", "erp_link_failed", "rental_billable_hours"],
		as_dict=True,
	)
	return bool(
		row
		and not row.sales_order
		and row.erp_link_failed
		and row.rental_billable_hours
		and frappe.db.get_value("Booking Event Type", row.event_type, "item")
	)


def approve_booking(name, now=None):
	"""The owner approves a booking that waits for approval (its e-mail confirmed; a rental has a deadline): it becomes
	Confirmed. After the deadline the request is refused (the expiry job frees its cells)."""
	db_now = logic.to_db(_aware(now))

	def work():
		with cells.unit_of_work():
			status, hold = cells.lock_bookings([name])[name]
			if status == logic.CONFIRMED and _order_due(name):
				return None  # approved before; the order did not come, try again (below), no second mail
			since, event_type = frappe.db.get_value("Booking", name, ["owner_pending_since", "event_type"])
			rental_gone = status == logic.EXPIRED and (
				frappe.db.get_value("Booking Event Type", event_type, "booking_mode") == "Rental"
			)
			if rental_gone or (since and hold is not None and hold < db_now):
				raise BookingError(MSG_DECISION_EXPIRED)
			if not logic.awaits_owner(status, hold, since):
				raise BookingError(MSG_NO_APPROVAL)
			doc = _locked(name)
			doc.status, doc.hold_expires_at, doc.owner_pending_since = logic.CONFIRMED, None, None
			# the files of the waiting booking (TENTATIVE) become CONFIRMED: a new revision
			doc.ics_sequence = (doc.ics_sequence or 0) + 1
			doc.save(ignore_permissions=True)
			return _result(doc)

	result = cells.retry_deadlock(work)
	if result is None:  # a retry of the order of an approved rental
		order.finalize(name)
		return _result(frappe.get_doc("Booking", name))
	erp.finalize_confirmation(name)
	order.finalize(name)  # a rental: Customer and draft Sales Order, only on the owner's approval
	notify.after_approve(name)
	return result


# --- cancel, mark, reschedule ------------------------------------------------------------------------------------


def _cutoff(doc, field, by, now):
	"""A booker may not change a confirmed booking inside the cutoff of its service; staff may."""
	if by == "Booker" and doc.status == logic.CONFIRMED:
		hours = frappe.db.get_value("Booking Event Type", doc.event_type, field)
		logic.check_cutoff(get_datetime(doc.start_utc), now, hours)


def cancel_booking(name, by="Staff", reason="", now=None):
	"""Cancel a booking: its cells are released in the same transaction, `ics_sequence` + 1, the mirror Event is
	removed. `by` is "Booker" (the cutoff applies) or "Staff"."""
	now = logic.to_db(_aware(now))
	told = []  # the booker had confirmed the address: he and the staff are told
	declined = []  # the owner turned down a request that was waiting for him (a rental)

	def work():
		told.clear()
		declined.clear()
		with cells.unit_of_work():
			cells.lock_bookings([name])
			doc = _locked(name)
			logic.check_transition(doc.status, logic.CANCELLED)
			_cutoff(doc, "cancel_cutoff_hours", by, now)
			waiting = logic.awaits_owner(doc.status, doc.hold_expires_at, doc.owner_pending_since)
			if doc.status in (logic.CONFIRMED, logic.NEEDS_ATTENTION) or waiting:
				told.append(True)
			if waiting and by == "Staff":
				declined.append(True)
			cells.delete_cells([name])
			doc.status, doc.hold_expires_at, doc.owner_pending_since = logic.CANCELLED, None, None
			doc.cancelled_by, doc.cancel_reason = by, reason or ""
			doc.ics_sequence = (doc.ics_sequence or 0) + 1
			doc.save(ignore_permissions=True)
			return _result(doc)

	result = cells.retry_deadlock(work)
	erp.drop_mirror(name)
	if told:
		notify.after_cancel(name, declined=bool(declined))
	return result


def mark_done(name, status, now=None):
	"""Mark a booking Completed or No-show (it must have started); its cells are released."""
	now = logic.to_db(_aware(now))

	def work():
		with cells.unit_of_work():
			cells.lock_bookings([name])
			doc = _locked(name)
			logic.check_transition(doc.status, status)
			if doc.status in (logic.CONFIRMED, logic.NEEDS_ATTENTION) and get_datetime(doc.start_utc) > now:
				raise BookingError(MSG_NOT_STARTED)
			cells.delete_cells([name])
			doc.status = status
			doc.save(ignore_permissions=True)
			return _result(doc)

	return cells.retry_deadlock(work)


def _reschedule(name, start, by, override, now):
	db_now, db_start = logic.to_db(now), logic.to_db(start)
	row = frappe.db.get_value("Booking", name, ["event_type", "status", "duration_minutes"], as_dict=True)
	if not row:
		raise frappe.DoesNotExistError(name)
	people = participants(name)
	current = [s for s, _ in people]
	# a rental keeps its own length (the service has no fixed duration); an appointment takes the service's
	is_rental = frappe.db.get_value("Booking Event Type", row.event_type, "booking_mode") == "Rental"
	minutes = row.duration_minutes if is_rental else None
	end = start + timedelta(minutes=minutes) if is_rental else None
	ctx = load_context(
		row.event_type, db_start, logic.to_db(end) if is_rental else db_start, db_now, exclude=name
	)
	if not ctx.specialists:
		raise BookingError(MSG_NOT_BOOKABLE)
	chosen = current[0] if ctx.mode == "single" else None
	if override:
		offered = [s.id for s in ctx.specialists]
	elif is_rental:
		offered = _offered_rental(ctx, start, end, now, chosen)
	else:
		offered = _offered(ctx, start, now, chosen)
	if ctx.mode == "collective":
		ranked = current
	elif ctx.mode == "single":
		ranked = [chosen]
	else:  # the same specialist first when free, then the round robin order of the others
		others = _ranked(ctx, [s for s in offered if s not in current[:1]], None)
		ranked = [*[s for s in current[:1] if s in offered], *others]
	if any(name not in ctx.people for name in ranked):  # a specialist that is no longer active
		raise BookingError(MSG_NOT_BOOKABLE)
	plans = logic.attempt_plans(ctx.mode, ranked, {name: ctx.capacity(name) for name in ranked})
	wins = [_window(ctx, plan, db_start, minutes) for plan in plans]
	issued = issue_token()
	with cells.unit_of_work():
		specs = sorted({n for plan in plans for n, _ in plan})
		with _cap_errors():
			cells.expire_overlapping_holds(
				specs, min(w[2] for w in wins), max(w[3] for w in wins), db_now, own=name
			)
		doc = _locked(name)
		if doc.status not in RESCHEDULABLE:
			raise BookingError(MSG_NOT_CHANGEABLE, current=doc.status)
		if doc.status in logic.HOLDS and doc.hold_expires_at and get_datetime(doc.hold_expires_at) < db_now:
			raise HoldEnded  # the hold is over: the expiry job would expire it, so it cannot be moved
		if get_datetime(doc.start_utc) == db_start:  # the same time: nothing changes, no token, no mail
			return {**_result(doc, False), "token": None, "left": []}
		_cutoff(doc, "reschedule_cutoff_hours", by, db_now)
		cells.delete_cells([name])
		for plan, win in zip(plans, wins, strict=True):
			try:
				with _cap_errors():
					cells.insert_cells(name, plan, win[2], win[3])
				break
			except SlotTaken:
				continue  # the statement left no rows; the next seat or candidate
		else:
			raise SlotTaken  # the rollback of the unit of work restores the old cells
		start_local, offset = logic.local_intent(ctx.zones[plan[0][0]], start)
		doc.update(
			{
				"specialist": plan[0][0],
				"seat": plan[0][1],
				"start_utc": win[0],
				"end_utc": win[1],
				"blocked_start_utc": win[2],
				"blocked_end_utc": win[3],
				"duration_minutes": int((win[1] - win[0]).total_seconds() // 60),
				"start_local": start_local,
				"schedule_zone": ctx.zones[plan[0][0]],
				"start_utc_offset_minutes": offset,
				"token_hash": issued.token_hash,
				"ics_sequence": (doc.ics_sequence or 0) + 1,
			}
		)
		if doc.status == logic.NEEDS_ATTENTION:  # staff chose a new time
			doc.status, doc.attention_reason = logic.CONFIRMED, None
		doc.save(ignore_permissions=True)
		left = [s for s in dict.fromkeys(current) if s not in {n for n, _ in plan}]  # no longer take part
		return {**_result(doc), "token": issued.token, "left": left}


def reschedule_booking(name, new_start, by="Staff", override=False, now=None):
	"""Move a booking to `new_start`: the SAME Booking (same `ics_uid`), `ics_sequence` + 1, a new token (returned
	once), the old cells deleted and the new ones inserted in ONE transaction; a clash rolls back and leaves the old
	time. The same specialist is tried first. Returns `{"name", "status", "changed", "token", "left"}` (`left`: the
	specialists that no longer take part). A move to the SAME time changes nothing: `changed` false, no token."""
	result = cells.retry_deadlock(_reschedule, name, _aware(new_start), by, override, _aware(now))
	erp.sync_mirror(name)
	notify.after_reschedule(result)
	return result


# --- tokens ------------------------------------------------------------------------------------------------------


def find_by_token(public_id, token):
	"""The name of the booking whose `public_id` and token match, else None; an unknown id and a wrong token cost the
	same and give the same answer."""
	row = frappe.db.get_value("Booking", {"public_id": public_id or ""}, ["name", "token_hash"], as_dict=True)
	ok = verify_token(token, row.token_hash if row and row.token_hash else NO_TOKEN_HASH)
	return row.name if row and ok else None


# --- webhook helper ----------------------------------------------------------------------------------------------


def foss_booking_webhook(doc):
	"""The fixed payload of `payload.webhook_payload` as JSON text, for the request structure of a Frappe `Webhook`
	(registered as a Jinja method by `hooks.py`)."""
	title = frappe.db.get_value("Booking Event Type", doc.event_type, "title")
	names = [
		frappe.db.get_value("Booking Specialist", name, "title") or name
		for name, _seat in participants(doc.name)
	]
	return json.dumps(webhook_payload(doc, title, names), ensure_ascii=False)


__all__ = [
	"activate_booking",
	"approve_booking",
	"book",
	"cancel_booking",
	"find_by_token",
	"foss_booking_webhook",
	"get_free_slots",
	"mark_done",
	"participants",
	"rental_quote",
	"reschedule_booking",
]
