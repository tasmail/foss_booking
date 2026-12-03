"""The data requests of a booker (plan 5, 6): record, mail the one-time link, export, confirm the erasure. Needs a
site: covered by `tests/integration`.

`record_request` does the SAME work for a known and an unknown address: it validates the format, counts the request,
inserts a `Booking Data Request` row and queues the job. It never reads a booking and sends nothing, so neither the
answer nor its time tells whether the address has bookings. The job `process_data_request` looks the address up by
its salted hash and, only if bookings exist, mails the link. A link is a random token whose hash is stored; it works
once (`take_nonce` is ONE atomic UPDATE, so two clicks at the same moment cannot both win) and for one day. A GET
changes nothing: the links open a page (milestone M4) whose button sends the POST.
"""

from datetime import datetime

import frappe
from frappe import _

from foss_booking.booking_core import logic as booking_logic
from foss_booking.booking_core.errors import BookingError
from foss_booking.booking_core.service import participants
from foss_booking.engine.tz import UTC
from foss_booking.notify import send
from foss_booking.privacy import logic

DOCTYPE = "Booking Data Request"


def _now():
	return booking_logic.to_db(datetime.now(UTC))


def _salt():
	from frappe.utils.password import get_encryption_key

	return get_encryption_key()


def _language(lang):
	settings = frappe.get_cached_doc("Booking Settings")
	return logic.pick_language(lang, logic.pick_language(settings.default_language))


def _identity(email, public_id, token):
	"""`(identity hash, extra values)` of a request: the salted hash of the address, or (a booking id with its token) the
	hash of the id. No database read."""
	if email:
		try:
			return booking_logic.email_hash(email, _salt()), {}
		except BookingError:
			frappe.throw(_(logic.MSG_ADDRESS))
	if isinstance(public_id, str) and public_id.strip() and isinstance(token, str) and token:
		import hashlib

		return hashlib.sha256(f"pid:{public_id.strip()}".encode()).hexdigest(), {
			"public_id": public_id.strip()[:40],
			"token_hash": logic.presented_hash(token),
		}
	frappe.throw(_(logic.MSG_ADDRESS))


def record_request(kind, email=None, public_id=None, token=None, lang=None):
	"""Record an export or erase request and queue its job; always the same neutral answer."""
	frappe.local.lang = _language(lang)
	answer = {"message": _(logic.MSG_REQUEST_SENT)}
	settings = frappe.get_cached_doc("Booking Settings")
	identity, extra = _identity(
		email, public_id, token
	)  # before the switch: the same error for a bad address on or off
	if not settings.enabled:
		return answer
	cache = frappe.cache()
	key = cache.make_key(logic.limit_key(kind, identity))
	count = cache.incr(key)
	if count == 1 or cache.ttl(key) < 0:
		cache.expire(key, 24 * 3600)
	if logic.over_limit(count, settings.data_mail_limit_per_day):
		return answer  # the same text; nothing is recorded, nothing is mailed
	doc = frappe.get_doc(
		{
			"doctype": DOCTYPE,
			"kind": kind,
			"status": logic.PENDING,
			"email_hash": identity if email else "",
			"language": frappe.local.lang,
			**extra,
		}
	).insert(ignore_permissions=True)
	frappe.enqueue(
		"foss_booking.privacy.service.process_data_request",
		queue="short",
		request_name=doc.name,
		enqueue_after_commit=True,
	)
	return answer


def _bookings_of(email_hash):
	return frappe.get_all(
		"Booking",
		filters={"booker_email_hash": email_hash, "erasure_status": ["!=", "Erased"]},
		fields=["name", "booker_email", "booker_name", "booker_language"],
		order_by="creation desc",
	)


def _resolve(req):
	"""The address hash of a request: its own, or the one of the booking that its id and token name (checked here, in the
	job, not in the request)."""
	if req.email_hash:
		return req.email_hash
	if req.public_id:
		row = frappe.db.get_value(
			"Booking", {"public_id": req.public_id}, ["booker_email_hash", "token_hash"], as_dict=True
		)
		if row and logic.token_matches(row.token_hash, req.token_hash):
			return row.booker_email_hash
	return None


def _finish_empty(name):
	frappe.db.set_value(
		DOCTYPE, name, {"status": logic.DONE, "email_hash": "", "public_id": "", "token_hash": ""}
	)
	frappe.db.commit()


def process_data_request(request_name, now=None):
	"""The job of a recorded request: find the bookings by the address hash; if there are none the request is Done and
	nothing is sent; else make the one-time link, store its hash and expiry, mail it. Returns True when a mail was queued."""
	req = frappe.get_doc(DOCTYPE, request_name, for_update=True)
	if req.status not in (logic.PENDING, logic.FAILED):
		frappe.db.rollback()
		return False
	identity = _resolve(req)
	found = _bookings_of(identity) if identity else []
	if not found:
		_finish_empty(request_name)
		return False
	nonce, nonce_hash = logic.new_link_token()
	frappe.db.set_value(
		DOCTYPE,
		request_name,
		{
			"nonce_hash": nonce_hash,
			"expires_at": logic.link_expiry(now or _now()),
			"email_hash": identity,
			"status": logic.MAILED,
		},
	)
	frappe.db.commit()
	newest = found[0]
	kind = "export_link" if req.kind == logic.EXPORT else "erase_link"
	try:
		send.send_data_link(
			request_name,
			newest.booker_email,
			kind,
			newest.booker_name,
			nonce,
			req.language or newest.booker_language,
		)
		frappe.db.commit()
	except Exception as error:  # noqa: BLE001 - the sweep tries again; log the kind only, never the address
		frappe.db.rollback()
		frappe.log_error(
			title="Booking: data mail not queued", message=f"{request_name} {type(error).__name__}"
		)
		frappe.db.set_value(DOCTYPE, request_name, {"status": logic.FAILED, "nonce_hash": ""})
		frappe.db.commit()
		return False
	return True


def take_nonce(nonce, kind, now=None):
	"""Use a one-time link: ONE atomic UPDATE sets Used when the request is Mailed, of this kind, and not expired.
	Returns `{"name", "email_hash"}` of the request, or None (unknown, used, expired and wrong kind alike)."""
	digest = logic.presented_hash(nonce)
	if not digest:
		return None
	frappe.db.sql(
		"""update `tabBooking Data Request` set status = %(used)s, used_at = %(now)s
		where nonce_hash = %(hash)s and kind = %(kind)s and status = %(mailed)s and expires_at > %(now)s""",
		{"used": logic.USED, "mailed": logic.MAILED, "now": now or _now(), "hash": digest, "kind": kind},
	)
	if frappe.db.sql("select row_count()")[0][0] != 1:
		return None
	return frappe.db.get_value(DOCTYPE, {"nonce_hash": digest}, ["name", "email_hash"], as_dict=True)


def export_rows(email_hash):
	"""The data of the bookings of ONE address, as `logic.export_document` takes it."""
	rows = []
	for name in frappe.get_all(
		"Booking", filters={"booker_email_hash": email_hash}, pluck="name", order_by="start_utc"
	):
		doc = frappe.get_doc("Booking", name)
		rows.append(
			{
				**{
					key: doc.get(key)
					for key in (
						"public_id",
						"status",
						"start_utc",
						"end_utc",
						"booker_name",
						"booker_email",
						"booker_phone",
						"booker_time_zone",
						"booker_language",
						"notes",
						"consent_at",
						"price_snapshot",
						"currency",
						"payment_status",
						"cancelled_by",
						"created_utc",
					)
				},
				"event_type": frappe.db.get_value("Booking Event Type", doc.event_type, "title"),
				"specialists": [
					frappe.db.get_value("Booking Specialist", s, "title") or s
					for s, _seat in participants(name)
				],
				"answers": [{"label": a.label, "value": a.value} for a in doc.answers if a.value],
			}
		)
	return rows


def download(nonce, lang=None):
	"""`download_my_data`: the export of the address the link was sent to; the link is used up."""
	frappe.local.lang = _language(lang)
	taken = take_nonce(nonce, logic.EXPORT)
	if not taken:
		frappe.db.rollback()
		frappe.throw(_(logic.MSG_LINK_INVALID))
	data = logic.export_document(datetime.now(UTC), export_rows(taken.email_hash))
	frappe.db.set_value(DOCTYPE, taken.name, {"status": logic.DONE, "email_hash": ""})
	return data


def confirm_erasure(nonce, lang=None):
	"""`confirm_erasure`: the link is used up and the erasure job is queued (after the commit of this request)."""
	frappe.local.lang = _language(lang)
	taken = take_nonce(nonce, logic.ERASE)
	if not taken:
		frappe.db.rollback()
		frappe.throw(_(logic.MSG_LINK_INVALID))
	frappe.enqueue(
		"foss_booking.privacy.erasure.erase_booker",
		queue="long",
		request_name=taken.name,
		enqueue_after_commit=True,
	)
	return {"message": _(logic.MSG_ERASURE_ACCEPTED)}
