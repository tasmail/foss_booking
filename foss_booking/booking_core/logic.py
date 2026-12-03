"""The pure rules of the booking core (plan 2.3): statuses, cells, candidate order, error classes, e-mail keys,
booking values. Standard library and the engine only, no Frappe. Times named `*_utc` are naive UTC datetimes (what
the database stores); the engine's aware datetimes are converted by `to_db` and `from_db`."""

import hashlib
import hmac
import re
from datetime import timedelta, timezone

from foss_booking.booking_core.errors import (
	MSG_CUTOFF,
	MSG_EMAIL,
	MSG_EMAIL_DAY_LIMIT,
	MSG_EMAIL_OPEN_LIMIT,
	MSG_NAME,
	MSG_TRANSITION,
	BookingError,
)
from foss_booking.engine.slots import pick_specialist
from foss_booking.engine.tz import load_zone
from foss_booking.rules import CELL

UTC = timezone.utc
PENDING_CONFIRMATION, PENDING_PAYMENT, CONFIRMED = "Pending confirmation", "Pending payment", "Confirmed"
NEEDS_ATTENTION, CANCELLED, COMPLETED = "Needs attention", "Cancelled", "Completed"
NO_SHOW, EXPIRED = "No-show", "Expired"
STATUSES = (
	PENDING_CONFIRMATION,
	PENDING_PAYMENT,
	CONFIRMED,
	NEEDS_ATTENTION,
	CANCELLED,
	COMPLETED,
	NO_SHOW,
	EXPIRED,
)
HOLDS = (PENDING_CONFIRMATION, PENDING_PAYMENT)  # statuses that hold their cells until `hold_expires_at`
ACTIVE = (*HOLDS, CONFIRMED)
TRANSITIONS = {
	PENDING_CONFIRMATION: {CONFIRMED, CANCELLED, EXPIRED, NEEDS_ATTENTION},
	PENDING_PAYMENT: {CONFIRMED, CANCELLED, EXPIRED, NEEDS_ATTENTION},
	CONFIRMED: {CANCELLED, COMPLETED, NO_SHOW, NEEDS_ATTENTION},
	NEEDS_ATTENTION: {CONFIRMED, CANCELLED, COMPLETED, NO_SHOW},
	EXPIRED: {CONFIRMED, NEEDS_ATTENTION},  # a late confirmation or a late payment
	CANCELLED: {NEEDS_ATTENTION},  # a late payment for a booking that staff cancelled
	COMPLETED: {NO_SHOW},  # a correction
	NO_SHOW: {COMPLETED},
}
TZ_RULES, LATE_PAYMENT = "tz_rules", "late_payment"
MAX_CELLS = 300  # cells of one participant: a day is 288 and one more when the start is off the grid
MAX_ROWS = 10_000  # the chunk size of `frappe.db.bulk_insert`: one booking must stay ONE statement
COLLECTIVE_MODE = "collective"  # the engine's mode names (`rules.ENGINE_MODES`)
DUPLICATE, DEADLOCK, TIMEOUT = "duplicate", "deadlock", "timeout"
ERRNO = {1062: DUPLICATE, 1213: DEADLOCK, 1205: TIMEOUT}
_EMAIL = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")


def to_db(instant):
	"""An aware datetime as the naive UTC datetime the database stores."""
	return instant.astimezone(UTC).replace(tzinfo=None)


def from_db(value):
	"""A naive UTC datetime of the database as an aware UTC datetime."""
	return value.replace(tzinfo=UTC)


# --- statuses ----------------------------------------------------------------------------------------------------


def can_transition(current, target):
	return target in TRANSITIONS.get(current, ())


def check_transition(current, target):
	if not can_transition(current, target):
		raise BookingError(MSG_TRANSITION, current=current, target=target)


def holds_cells(status, reason=None):
	"""Whether a booking in this status keeps cells: holds and confirmed ones, and a `tz_rules` Needs attention (its
	old time stays blocked until staff decide). Everything else has none."""
	return status in ACTIVE or (status == NEEDS_ATTENTION and reason == TZ_RULES)


def initial_state(through, confirm_by_email, approval, now, hold_minutes):
	"""`(status, hold_expires_at)` of a new booking. Staff bookings are confirmed at once. A booker confirms the
	e-mail first (a hold of `hold_minutes`); with owner approval the booking then waits with NO expiry (the owner
	decides), which is also the state of a booking that needs no e-mail step."""
	if through == "Desk":
		return CONFIRMED, None
	if confirm_by_email:
		return PENDING_CONFIRMATION, now + timedelta(minutes=hold_minutes)
	return (PENDING_CONFIRMATION, None) if approval else (CONFIRMED, None)


# --- cells -------------------------------------------------------------------------------------------------------


def cell_starts(start, end):
	"""The starts of the 5-minute cells that cover `[start, end)` (naive UTC): from `start` rounded down to a cell
	to the cell that contains the last minute. A range that is not on the grid blocks the whole cells it touches."""
	if end <= start:
		raise ValueError("a booking must end after it starts")
	first = start.replace(minute=start.minute - start.minute % CELL, second=0, microsecond=0)
	count = -(-int((end - first).total_seconds()) // (CELL * 60))
	if count > MAX_CELLS:
		raise ValueError("a booking cannot block more than a day")
	return [first + timedelta(minutes=CELL * index) for index in range(count)]


def cell_rows(participants, start, end):
	"""`(cell_start, specialist, seat)` for every cell of every `(specialist, seat)` participant, in the fixed
	order of the ONE multi-row insert: by cell start, then specialist, then seat. Two overlapping bookings take
	their index locks in the same order, which makes deadlocks rare."""
	starts = cell_starts(start, end)
	rows = sorted((cell, specialist, seat) for cell in starts for specialist, seat in participants)
	if len(rows) > MAX_ROWS:
		raise ValueError("too many cells for one statement")
	return rows


def cell_name(specialist, cell_start, seat):
	"""The `name` of a cell: a hash of its key, so the name is unique exactly when the key is."""
	key = f"{specialist}\x1f{cell_start:%Y-%m-%d %H:%M:%S}\x1f{seat}"
	return hashlib.sha256(key.encode("utf-8")).hexdigest()


def blocked_range(start, end, buffer_before=0, buffer_after=0):
	"""`(blocked_start, blocked_end)`: the booking with the buffers that applied when it was made."""
	return start - timedelta(minutes=buffer_before), end + timedelta(minutes=buffer_after)


# --- who is tried, in which order --------------------------------------------------------------------------------


def rank_candidates(candidates, last_booked, sort_order=None):
	"""Round robin order: the candidate booked least recently first (`pick_specialist` repeatedly), so the first one is
	what the engine picks and the next ones are the retries after a cell collision."""
	rest, ranked = list(candidates), []
	while rest:
		chosen = pick_specialist(rest, last_booked, sort_order)
		ranked.append(chosen)
		rest.remove(chosen)
	return ranked


def attempt_plans(mode, ranked, capacity):
	"""The attempts of step B, in order; each is a list of `(specialist, seat)` written in one insert.

	`single` and `round_robin`: for each candidate in turn, the seats 1..capacity (all cells of a booking use one seat);
	`collective`: one attempt, seat 1 for every participant (collective services need capacity 1)."""
	if mode == COLLECTIVE_MODE:
		return [[(specialist, 1) for specialist in ranked]]
	return [
		[(specialist, seat)]
		for specialist in ranked
		for seat in range(1, (capacity.get(specialist) or 1) + 1)
	]


# --- database errors ---------------------------------------------------------------------------------------------


def classify_db_error(exc):
	"""Classify a database error by its class and its errno (no Frappe import, so fakes work in the tests):

	- `frappe.QueryDeadlockError` / `frappe.QueryTimeoutError` (what `Database.sql` makes of a deadlock and a lock
	  wait timeout; the original error is in `args[0]`) -> `DEADLOCK` / `TIMEOUT`;
	- a raw `IntegrityError` with errno 1062 (a duplicate key has no wrapper) -> `DUPLICATE`;
	- a raw error with errno 1213 / 1205 -> `DEADLOCK` / `TIMEOUT`;
	- anything else -> None, and the caller re-raises it."""
	name = type(exc).__name__
	if name == "QueryDeadlockError":
		return DEADLOCK
	if name == "QueryTimeoutError":
		return TIMEOUT
	code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
	if code == 1062:
		return DUPLICATE if "IntegrityError" in {cls.__name__ for cls in type(exc).__mro__} else None
	return ERRNO.get(code)


# --- booker data -------------------------------------------------------------------------------------------------


def normalise_email(value):
	"""The lower-cased, trimmed address; `BookingError` when it is not an address."""
	text = (value or "").strip().lower()
	if len(text) > 140 or not _EMAIL.fullmatch(text):
		raise BookingError(MSG_EMAIL)
	return text


def email_hash(email, salt):
	"""Salted SHA-256 of the normalised address (the key of the per-address limits; not reversible)."""
	return hmac.new(salt.encode("utf-8"), normalise_email(email).encode("utf-8"), hashlib.sha256).hexdigest()


def check_booker(booker):
	"""Return the booker's data cleaned: `name`, normalised `email`, `phone`, `time_zone`, `language`."""
	name = (booker.get("name") or "").strip()
	if not name:
		raise BookingError(MSG_NAME)
	return {
		"name": name[:140],
		"email": normalise_email(booker.get("email")),
		"phone": (booker.get("phone") or "").strip()[:140],
		"time_zone": (booker.get("time_zone") or "").strip(),
		"language": booker.get("language") or "",
		"notes": (booker.get("notes") or "").strip(),
	}


def check_email_limits(today, open_now, max_per_day, max_open):
	"""The per-address limits of Booking Settings (0 = no limit): bookings made in the last day, bookings still open."""
	if max_per_day and today >= max_per_day:
		raise BookingError(MSG_EMAIL_DAY_LIMIT)
	if max_open and open_now >= max_open:
		raise BookingError(MSG_EMAIL_OPEN_LIMIT)


def too_late_to_change(start, now, cutoff_hours):
	"""True when a booker may no longer cancel or reschedule: inside `cutoff_hours` before the start, or after it."""
	return now >= start - timedelta(hours=cutoff_hours or 0)


def check_cutoff(start, now, cutoff_hours):
	if too_late_to_change(start, now, cutoff_hours):
		raise BookingError(MSG_CUTOFF)


def local_intent(zone_name, start):
	"""`(wall-clock start, UTC offset in minutes)` of an aware instant in a zone (plan 2.2): the offset carries the
	fold, so the repeated autumn hour is unambiguous."""
	local = start.astimezone(load_zone(zone_name))
	return local.replace(tzinfo=None), int(local.utcoffset().total_seconds() // 60)


# --- the booking row ---------------------------------------------------------------------------------------------


def booking_values(
	*,
	event,
	participants,
	start,
	end,
	blocked,
	zone,
	state,
	public_id,
	token_hash,
	booker,
	host,
	source,
	through,
	answers=(),
	price=0,
	currency=None,
):
	"""The field values of a new `Booking` (naive UTC datetimes in `start`, `end`, `blocked`). Only the HASH of the
	token is stored: the token itself is never part of the values. `participants` are `(specialist, seat)`, the first
	one is the main specialist; a collective booking lists everyone in `specialist_rows`."""
	main, seat = participants[0]
	local, offset = local_intent(zone, from_db(start))
	values = {
		"doctype": "Booking",
		"public_id": public_id,
		"status": state[0],
		"hold_expires_at": state[1],
		"token_hash": token_hash,
		"event_type": event["name"],
		"specialist": main,
		"seat": seat,
		"duration_minutes": int((end - start).total_seconds() // 60),
		"location_snapshot": event.get("location") or "",
		"start_utc": start,
		"end_utc": end,
		"blocked_start_utc": blocked[0],
		"blocked_end_utc": blocked[1],
		"start_local": local,
		"schedule_zone": zone,
		"start_utc_offset_minutes": offset,
		"ics_uid": f"{public_id}@{host}",
		"ics_sequence": 0,
		"booker_name": booker["name"],
		"booker_email": booker["email"],
		"booker_email_hash": booker.get("email_hash"),
		"booker_phone": booker["phone"],
		"booker_time_zone": booker["time_zone"],
		"booker_language": booker["language"] or None,
		"notes": booker["notes"],
		"answers": [dict(answer) for answer in answers],
		"price_snapshot": price or 0,
		"currency": currency,
		"source": source,
		"created_through": through,
	}
	if event["mode"] == COLLECTIVE_MODE:
		values["specialist_rows"] = [{"specialist": name, "seat": number} for name, number in participants]
	return values


def window(start, duration, buffer_before, buffer_after):
	"""`(start, end, blocked_start, blocked_end)` of a booking of `duration` minutes starting at `start`."""
	end = start + timedelta(minutes=duration)
	return (start, end, *blocked_range(start, end, buffer_before, buffer_after))


__all__ = [
	"ACTIVE",
	"HOLDS",
	"STATUSES",
	"TRANSITIONS",
	"attempt_plans",
	"blocked_range",
	"booking_values",
	"can_transition",
	"cell_name",
	"cell_rows",
	"cell_starts",
	"check_booker",
	"check_cutoff",
	"check_email_limits",
	"check_transition",
	"classify_db_error",
	"email_hash",
	"from_db",
	"holds_cells",
	"initial_state",
	"local_intent",
	"normalise_email",
	"rank_candidates",
	"to_db",
	"too_late_to_change",
	"window",
]
