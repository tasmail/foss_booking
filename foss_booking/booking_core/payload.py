"""The webhook payload of a booking (plan 0a review): a FIXED set of fields, built by this function only.

Frappe's own `Webhook` DocType (configured by the owner, see the docs of M5) can send it on the events of `Booking`:
set the request structure to JSON and the body to `{{ foss_booking_webhook(doc) }}` (the Jinja method of this app
returns this payload as JSON). The payload never holds `token_hash`, the answers, the booker's name, e-mail, phone or
notes, and a new `Booking` field never appears in it by itself.

Fields: `public_id`, `status`, `start_utc` and `end_utc` (ISO 8601, UTC, `Z`), `event_type` (the title of the
service), `specialists` (the titles of the specialists, one for a single or round robin service, all for a collective
one).
"""

from foss_booking.rules import parse_datetime

FIELDS = ("public_id", "status", "start_utc", "end_utc", "event_type", "specialists")


def _iso(value):
	return parse_datetime(value).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def webhook_payload(booking, event_title, specialist_names):
	"""`booking` is anything with `.get` (a `Booking` or a dict); only the fixed fields are read from it."""
	return {
		"public_id": booking.get("public_id"),
		"status": booking.get("status"),
		"start_utc": _iso(booking.get("start_utc")),
		"end_utc": _iso(booking.get("end_utc")),
		"event_type": event_title,
		"specialists": list(specialist_names),
	}
