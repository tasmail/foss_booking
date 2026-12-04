"""The pure rules of the data rights (plan 5, 6): requests, one-time links, retention, redaction, the export. No Frappe."""

import calendar
import hmac
from datetime import timedelta

from foss_booking.engine.tokens import hash_token, issue_token
from foss_booking.rules import LANGUAGES, parse_datetime

EXPORT, ERASE = "Export", "Erase"
PENDING, MAILED, USED, RUNNING, DONE, FAILED, EXPIRED = (
	"Pending",
	"Mailed",
	"Used",
	"Running",
	"Done",
	"Failed",
	"Expired",
)
LINK_HOURS = 24  # a one-time link works for one day
REQUEST_KEEP_DAYS = 7  # a request row is kept this long after its link expired
ERASED = "[erased]"  # the name of an erased booker (a Booking needs a name)
KEEP_PAID = "Do not erase paid bookings at all"
KEPT_FIELDS = (
	"price_snapshot",
	"rate_snapshot",
	"rental_billable_hours",
	"currency",
	"payment_status",
	"start_utc",
	"end_utc",
	"status",
	"public_id",
)
FUTURE_STATUSES = ("Pending confirmation", "Pending payment", "Confirmed", "Needs attention")
EXPORT_VERSION = 1
MSG_REQUEST_SENT = (
	"If this address has bookings, we have sent a message with a link. The link works for one day."
)
MSG_LINK_INVALID = "This link is no longer valid. Please request a new one."
MSG_ERASURE_ACCEPTED = "Your request is accepted. Your data will be erased shortly."
MSG_REFUND = "Refund needed for booking {booking}: the booker asked for the erasure of his data."
REFUND_MARKER = (
	"[foss_booking:refund]"  # starts the description of the refund ToDo; the erasure keeps only these
)
MSG_ADDRESS = "Enter a valid e-mail address."


def pick_language(lang, fallback="en"):
	"""The language of an answer: `lang` when it is one of ours, else the fallback."""
	return lang if lang in LANGUAGES else fallback


def new_link_token():
	"""`(token, hash)` of a one-time link: only the hash is stored."""
	issued = issue_token()
	return issued.token, issued.token_hash


def link_expiry(now):
	return now + timedelta(hours=LINK_HOURS)


def link_usable(status, expires_at, now):
	"""A link works once: while the request is `Mailed` and the expiry is ahead."""
	return status == MAILED and expires_at is not None and expires_at > now


def token_matches(stored_hash, presented_hash):
	"""Constant-time comparison of two hashes (the token of a booking that the request carried, and the booking's)."""
	return bool(stored_hash) and bool(presented_hash) and hmac.compare_digest(stored_hash, presented_hash)


def presented_hash(token):
	return hash_token(token) if isinstance(token, str) and token else ""


def limit_key(kind, identity):
	"""The counter key of a request: per kind and per identity (the address hash, or the hash of a booking id), counted
	for EVERY request, known or not."""
	return f"foss_booking:data:{kind.lower()}:{identity}"


def over_limit(count, maximum):
	"""Whether the `count`-th request of a day is over the limit (0 or less = no limit)."""
	return bool(maximum) and maximum > 0 and count > maximum


def subtract_months(moment, months):
	"""`moment` minus whole calendar months; the day is cut to the length of the month (31 March - 1 month = 28 or 29
	February)."""
	index = moment.year * 12 + moment.month - 1 - months
	year, month = divmod(index, 12)
	month += 1
	return moment.replace(year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1]))


def retention_cutoff(now, months):
	"""The time before which a booking has ended long enough to be erased, or None when `months` is 0 or less (keep)."""
	return subtract_months(now, months) if months and months > 0 else None


def request_cutoff(now):
	"""A request whose link expired before this time is deleted."""
	return now - timedelta(days=REQUEST_KEEP_DAYS)


def is_paid(booking):
	"""A booking with a payment or an invoice: its money data may be kept for the owner's records. A draft Sales Order
	of a rental is not a payment (the erasure deletes it)."""
	return bool(booking.get("payment_status") in ("Paid", "Refunded") or booking.get("sales_invoice"))


def may_erase(booking, paid_policy):
	"""Whether a booking is erased at all: a paid one is skipped when the owner chose to keep paid bookings whole."""
	return not (is_paid(booking) and paid_policy == KEEP_PAID)


def redaction(keep_by_law, paid):
	"""The `Booking` values written by an erasure. Money, times, status and the public id are never in it; the payment
	reference goes unless the owner states that law requires keeping it (and only a paid booking has one)."""
	values = {
		"booker_name": ERASED,
		"booker_email": "",
		"booker_phone": "",
		"booker_time_zone": "",
		"notes": "",
		"staff_notes": "",
		"token_hash": "",
		"booker_email_hash": "",
		"contact": None,
		"lead": None,
		"customer": None,
		"cancel_reason": "",
		"erasure_status": "Erased",
		"erasure_request": None,
	}
	if not (keep_by_law and paid):
		values["payment_reference"] = ""
	return values


def _iso(value):
	return parse_datetime(value).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def export_document(generated_at, bookings):
	"""The JSON-ready export. `bookings` are dicts of ONE booker's rows (`privacy.service.export_rows`). Only the
	booker's own data goes in: the specialists by title, the answers, the consent; never a token, a hash, a link to a
	record, a staff reason or another person's data."""
	return {
		"format": "foss_booking.my_data",
		"version": EXPORT_VERSION,
		"generated_at": _iso(generated_at),
		"bookings": [
			{
				"id": b["public_id"],
				"status": b["status"],
				"service": b["event_type"],
				"specialists": list(b["specialists"]),
				"start_utc": _iso(b["start_utc"]),
				"end_utc": _iso(b["end_utc"]),
				"name": b["booker_name"],
				"email": b["booker_email"],
				"phone": b["booker_phone"],
				"time_zone": b["booker_time_zone"],
				"language": b["booker_language"],
				"notes": b["notes"],
				"answers": [{"question": a["label"], "answer": a["value"]} for a in b["answers"]],
				"consent_at": _iso(b["consent_at"]),
				"price": b["price_snapshot"],
				"currency": b["currency"],
				"payment_status": b["payment_status"],
				"cancelled_by": b["cancelled_by"],
				"created_at": _iso(b["created_utc"]),
			}
			for b in bookings
		],
	}
