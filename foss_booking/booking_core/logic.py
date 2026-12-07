"""The pure rules of the booking core (plan 2.3): statuses, cells, candidate order, error classes, e-mail keys,
booking values. Standard library and the engine only, no Frappe. Times named `*_utc` are naive UTC datetimes (what
the database stores); the engine's aware datetimes are converted by `to_db` and `from_db`."""

import hashlib
import hmac
import re
from datetime import datetime, time, timedelta, timezone

from foss_booking.booking_core.errors import (
	MSG_ANSWERS,
	MSG_CUTOFF,
	MSG_EMAIL,
	MSG_EMAIL_DAY_LIMIT,
	MSG_EMAIL_OPEN_LIMIT,
	MSG_NAME,
	MSG_PHONE,
	MSG_TIME,
	MSG_TRANSITION,
	BookingError,
)
from foss_booking.engine.slots import pick_resource
from foss_booking.engine.tz import first_instant, load_zone, local_date, next_day_start
from foss_booking.rules import CELL, LANGUAGES, parse_datetime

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
OPEN = (*ACTIVE, NEEDS_ATTENTION)  # every status that is not final: the booking still matters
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
MAX_CELLS = 9600  # cells of one participant: 33 days (31 days of rental and a day of buffer each side: 9504)
MAX_ROWS = 10_000  # the chunk size of `frappe.db.bulk_insert`: one booking must stay ONE statement
COLLECTIVE_MODE = "collective"  # the engine's mode names (`rules.ENGINE_MODES`)
DUPLICATE, DEADLOCK, TIMEOUT = "duplicate", "deadlock", "timeout"
ERRNO = {1062: DUPLICATE, 1213: DEADLOCK, 1205: TIMEOUT}
MAX_NAME, MAX_NOTES, MAX_ANSWER, MAX_REASON, MAX_ZONE = 140, 2000, 2000, 500, 64  # caps of the text input
MIN_YEAR, MAX_YEAR = 2000, 2100  # the dates the core accepts
PROTECTED_FIELDS = (
	"status",
	"start_utc",
	"end_utc",
	"blocked_start_utc",
	"blocked_end_utc",
	"resource",
	"seat",
)
_PHONE = re.compile(r"[0-9 +_,.*#()-]{1,20}")  # what Frappe's own phone check accepts
_EMAIL = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")


def to_db(instant):
	"""An aware datetime as the naive UTC datetime the database stores."""
	return instant.astimezone(UTC).replace(tzinfo=None)


def creation_to_utc(value, zone_name):
	"""A `creation` of the database (a naive wall-clock time of the system zone `zone_name`) as a naive UTC datetime:
	the backfill of `Booking.created_utc` for rows made before the field existed. An ambiguous or missing local time
	takes the first instant. A row without a `creation` gives None."""
	if value is None:
		return None
	return first_instant(load_zone(zone_name), value).astimezone(UTC).replace(tzinfo=None)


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


def owner_deadline(now, hours):
	"""The moment a rental request that waits for the owner expires: `now + hours` (a length of time, so a clock change
	does not matter), or None when `hours` is 0 or less (no deadline)."""
	return now + timedelta(hours=hours) if hours and hours > 0 else None


def owner_state(state, is_rental, now, hours):
	"""`(state, owner_pending_since)` of a new booking: a rental that waits for the owner at once (no e-mail step) gets
	its decision deadline as the hold, with the marker; every other state stays as it is, with no marker."""
	if is_rental and state == (PENDING_CONFIRMATION, None):
		deadline = owner_deadline(now, hours)
		if deadline:
			return (PENDING_CONFIRMATION, deadline), now
	return state, None


def awaits_owner(status, hold_expires_at, owner_pending_since):
	"""Whether a booking waits for the owner's decision: Pending confirmation with no expiry (no deadline, or a booking
	that needs no e-mail step), or with the e-mail confirmed (`owner_pending_since`) and a deadline. A hold without the
	marker is a booking that still waits for the booker's e-mail."""
	return status == PENDING_CONFIRMATION and (hold_expires_at is None or owner_pending_since is not None)


# --- cells -------------------------------------------------------------------------------------------------------


class CellCapError(ValueError):
	"""A booking that blocks more cells than one statement takes."""


def cell_starts(start, end):
	"""The starts of the 5-minute cells that cover `[start, end)` (naive UTC): from `start` rounded down to a cell
	to the cell that contains the last minute. A range that is not on the grid blocks the whole cells it touches."""
	if end <= start:
		raise ValueError("a booking must end after it starts")
	first = start.replace(minute=start.minute - start.minute % CELL, second=0, microsecond=0)
	count = -(-int((end - first).total_seconds()) // (CELL * 60))
	if count > MAX_CELLS:
		raise CellCapError("a booking cannot block more than 9600 cells")
	return [first + timedelta(minutes=CELL * index) for index in range(count)]


def cell_rows(participants, start, end):
	"""`(cell_start, resource, seat)` for every cell of every `(resource, seat)` participant, in the fixed
	order of the ONE multi-row insert: by cell start, then resource, then seat. Two overlapping bookings take
	their index locks in the same order, which makes deadlocks rare."""
	starts = cell_starts(start, end)
	rows = sorted((cell, resource, seat) for cell in starts for resource, seat in participants)
	if len(rows) > MAX_ROWS:
		raise CellCapError("too many cells for one statement")
	return rows


def cell_name(resource, cell_start, seat):
	"""The `name` of a cell: a hash of its key, so the name is unique exactly when the key is."""
	key = f"{resource}\x1f{cell_start:%Y-%m-%d %H:%M:%S}\x1f{seat}"
	return hashlib.sha256(key.encode("utf-8")).hexdigest()


def blocked_range(start, end, buffer_before=0, buffer_after=0):
	"""`(blocked_start, blocked_end)`: the booking with the buffers that applied when it was made."""
	return start - timedelta(minutes=buffer_before), end + timedelta(minutes=buffer_after)


# --- who is tried, in which order --------------------------------------------------------------------------------


def rank_candidates(candidates, last_booked, sort_order=None):
	"""Round robin order: the candidate booked least recently first (`pick_resource` repeatedly), so the first one is
	what the engine picks and the next ones are the retries after a cell collision."""
	rest, ranked = list(candidates), []
	while rest:
		chosen = pick_resource(rest, last_booked, sort_order)
		ranked.append(chosen)
		rest.remove(chosen)
	return ranked


def attempt_plans(mode, ranked, capacity):
	"""The attempts of step B, in order; each is a list of `(resource, seat)` written in one insert.

	`single` and `round_robin`: for each candidate in turn, the seats 1..capacity (all cells of a booking use one seat);
	`collective`: one attempt, seat 1 for every participant (collective services need capacity 1)."""
	if mode == COLLECTIVE_MODE:
		return [[(resource, 1) for resource in ranked]]
	return [[(resource, seat)] for resource in ranked for seat in range(1, (capacity.get(resource) or 1) + 1)]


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
	text = value.strip().lower() if isinstance(value, str) else ""
	if len(text) > 140 or not _EMAIL.fullmatch(text):
		raise BookingError(MSG_EMAIL)
	return text


def email_hash(email, salt):
	"""Salted SHA-256 of the normalised address (the key of the per-address limits; not reversible)."""
	return hmac.new(salt.encode("utf-8"), normalise_email(email).encode("utf-8"), hashlib.sha256).hexdigest()


def cap(value, limit):
	"""A trimmed text of at most `limit` characters; anything that is not a str is empty."""
	return value.strip()[:limit] if isinstance(value, str) else ""


def parse_instant(value):
	"""An aware UTC datetime from an aware datetime or an ISO 8601 text; `BookingError` for anything else (garbage, a
	naive time, a year outside `MIN_YEAR` .. `MAX_YEAR`)."""
	try:
		if isinstance(value, str):
			value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
		if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
			raise ValueError(value)
		value = value.astimezone(UTC)
	except (ValueError, OverflowError, TypeError) as exc:
		raise BookingError(MSG_TIME) from exc
	if not MIN_YEAR <= value.year <= MAX_YEAR:
		raise BookingError(MSG_TIME)
	return value


def check_booker(booker):
	"""Return the booker's data cleaned and capped: `name`, normalised `email`, `phone`, `time_zone` (a valid IANA
	name or empty), `language` (one of ours or empty), `notes`, `consent` (true only when given as `True`). Anything unusable is a `BookingError`."""
	if not isinstance(booker, dict):
		raise BookingError(MSG_NAME)
	name = cap(booker.get("name"), MAX_NAME)
	if not name:
		raise BookingError(MSG_NAME)
	phone = cap(booker.get("phone"), 100)
	if phone and not _PHONE.fullmatch(phone):
		raise BookingError(MSG_PHONE)
	zone = cap(booker.get("time_zone"), MAX_ZONE)
	try:
		load_zone(zone)
	except ValueError:
		zone = ""
	language = booker.get("language")
	return {
		"name": name,
		"email": normalise_email(booker.get("email")),
		"phone": phone,
		"time_zone": zone,
		"language": language if language in LANGUAGES else "",
		"notes": cap(booker.get("notes"), MAX_NOTES),
		"consent": booker.get("consent") is True,
	}


def clean_answers(given):
	"""`{question name: answer text}` of the answers a booker sent (a list of `{"question", "value"}`); a wrong shape
	is a `BookingError`, a long answer is cut."""
	if given is None:
		return {}
	if not isinstance(given, (list, tuple)):
		raise BookingError(MSG_ANSWERS)
	result = {}
	for item in given:
		if not isinstance(item, dict) or not isinstance(item.get("question"), str):
			raise BookingError(MSG_ANSWERS)
		value = item.get("value")
		if value is not None and not isinstance(value, str):
			raise BookingError(MSG_ANSWERS)
		result[item["question"]] = cap(value, MAX_ANSWER)
	return result


def local_day_range(zone_name, start):
	"""`(low, high)` naive UTC of the local calendar day of the aware instant `start` in the zone: what the daily
	limit counts per resource."""
	zone = load_zone(zone_name)
	day = local_date(zone, start)
	return to_db(first_instant(zone, datetime.combine(day, time(0, 0)))), to_db(next_day_start(zone, day))


def protected_changes(before, after):
	"""The names of the protected fields (status, times, resource, seat, participant rows) whose value differs.
	Both arguments are dicts of the field values; `resource_rows` is a list of `(resource, seat)`; a time may be
	a datetime or its text."""

	def norm(name, value):
		if name.endswith("_utc") and value:
			return parse_datetime(value)
		return value if value != "" else None

	return [
		name
		for name in (*PROTECTED_FIELDS, "resource_rows")
		if norm(name, before.get(name)) != norm(name, after.get(name))
	]


def check_email_limits(today, open_now, max_per_day, max_open):
	"""The per-address limits of Booking Settings (0 = no limit): bookings made in the last day, bookings still open."""
	if max_per_day and today >= max_per_day:
		raise BookingError(MSG_EMAIL_DAY_LIMIT)
	if max_open and open_now >= max_open:
		raise BookingError(MSG_EMAIL_OPEN_LIMIT)


def too_late_to_change(start, now, cutoff_hours):
	"""True when a booker may no longer cancel or reschedule: inside `cutoff_hours` before the start, or after it."""
	return now >= start - timedelta(hours=cutoff_hours or 0)


def order_keeps_booking(sales_order, quotation, reschedule):
	"""True when a booker may not cancel or move a booking whatever the time: a Sales Order took it, or (moving only) it
	is the period of a shop request. The one rule of the server (`service._cutoff`) and of the manage page."""
	return bool(sales_order or (reschedule and quotation))


def check_cutoff(start, now, cutoff_hours):
	if too_late_to_change(start, now, cutoff_hours):
		raise BookingError(MSG_CUTOFF)


def local_intent(zone_name, start):
	"""`(wall-clock start, UTC offset in minutes)` of an aware instant in a zone (plan 2.2): the offset carries the
	fold, so the repeated autumn hour is unambiguous."""
	local = start.astimezone(load_zone(zone_name))
	return local.replace(tzinfo=None), int(local.utcoffset().total_seconds() // 60)


def derive_instant(zone_name, start_local, offset_minutes):
	"""The naive UTC start that the stored wall-clock intent (`start_local` in `zone_name` with the UTC offset it had
	when it was booked) means under the zone rules in force NOW (plan 2.2, 2.3). Of the readings of the wall time the
	one whose offset is still the stored one wins, so an unchanged rule gives back the stored start exactly (also in the
	repeated autumn hour); when no reading has that offset the rules changed and the first instant of that wall time
	is returned. `recheck_future_bookings` compares it with the stored start."""
	zone = load_zone(zone_name)
	for fold in (0, 1):
		candidate = start_local.replace(tzinfo=zone, fold=fold)
		if int(candidate.utcoffset().total_seconds() // 60) == offset_minutes:
			instant = candidate.astimezone(UTC)
			if instant.astimezone(zone).replace(tzinfo=None) == start_local:  # the wall time exists
				return to_db(instant)
	return to_db(first_instant(zone, start_local))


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
	consent_at=None,
	rental=None,
	owner_pending_since=None,
):
	"""The field values of a new `Booking` (naive UTC datetimes in `start`, `end`, `blocked`). Only the HASH of the
	token is stored: the token itself is never part of the values. `participants` are `(resource, seat)`, the first
	one is the main resource; a collective booking lists everyone in `resource_rows`."""
	main, seat = participants[0]
	local, offset = local_intent(zone, from_db(start))
	values = {
		"doctype": "Booking",
		"public_id": public_id,
		"status": state[0],
		"hold_expires_at": state[1],
		"owner_pending_since": owner_pending_since,
		"token_hash": token_hash,
		"offer": event["name"],
		"resource": main,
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
		"rate_snapshot": rental.rate
		if rental
		else 0,  # a rental: the rate and the hours the total was made of
		"rental_billable_hours": rental.billable_hours if rental else 0,
		"source": source,
		"created_through": through,
	}
	if booker.get("consent") and consent_at:
		values["consent_at"] = consent_at  # the moment the booker ticked the consent box
	if event["mode"] == COLLECTIVE_MODE:
		values["resource_rows"] = [{"resource": name, "seat": number} for name, number in participants]
	return values


def window(start, duration, buffer_before, buffer_after):
	"""`(start, end, blocked_start, blocked_end)` of a booking of `duration` minutes starting at `start`."""
	end = start + timedelta(minutes=duration)
	return (start, end, *blocked_range(start, end, buffer_before, buffer_after))


__all__ = [
	"ACTIVE",
	"HOLDS",
	"OPEN",
	"STATUSES",
	"TRANSITIONS",
	"CellCapError",
	"attempt_plans",
	"awaits_owner",
	"blocked_range",
	"booking_values",
	"can_transition",
	"cap",
	"cell_name",
	"cell_rows",
	"cell_starts",
	"check_booker",
	"check_cutoff",
	"check_email_limits",
	"check_transition",
	"classify_db_error",
	"clean_answers",
	"derive_instant",
	"email_hash",
	"from_db",
	"holds_cells",
	"initial_state",
	"local_day_range",
	"local_intent",
	"normalise_email",
	"owner_deadline",
	"owner_state",
	"parse_instant",
	"protected_changes",
	"rank_candidates",
	"to_db",
	"too_late_to_change",
	"window",
]
