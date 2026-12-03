"""The scheduler jobs of the data rights (plan 2.3, 5). Needs a site: covered by `tests/integration`.

`purge_old_data` (daily): (1) the retention: bookings that ended more than `retention_months` ago are erased with the
same code as a guest's erasure (`privacy.erasure`), a paid one only when `retention_applies_to_paid` is on and
`paid_bookings_retention` allows it; (2) the data requests: an unused expired link is marked Expired and a request row is
deleted seven days after its link expired, with its mails; (3) the Webhook Request Log rows of bookings older than
`mail_body_retention_days`; (4) the queued mails of erased bookings, once they are sent. Each part takes at most `BATCH`
rows; a full batch queues the next run; the job exits at once when the app is off or there is nothing to do.
`process_data_requests` (every five minutes) is the safety net of the requests: it picks Pending and Failed ones and the
erase requests that were confirmed but not finished.
"""

from datetime import datetime, timedelta

import frappe

from foss_booking.booking_core import logic as booking_logic
from foss_booking.engine.tz import UTC
from foss_booking.privacy import erasure, service
from foss_booking.privacy import logic as privacy

BATCH = 200
PAID_FIELDS = ["name", "payment_status", "sales_order", "sales_invoice"]


def _retention(now, settings):
	"""Erase the bookings that ended before the cutoff. Returns the number of bookings redacted."""
	cutoff = privacy.retention_cutoff(now, settings.retention_months or 0)
	if cutoff is None:
		return 0
	policy = settings.paid_bookings_retention
	rows = frappe.get_all(
		"Booking",
		filters={
			"status": ["in", booking_logic.STATUSES],
			"end_utc": ["<", cutoff],
			"erasure_status": "None",
		},
		fields=PAID_FIELDS,
		order_by="end_utc",
		limit=BATCH,
	)
	names = [
		row.name
		for row in rows
		if privacy.may_erase(row, policy) and (settings.retention_applies_to_paid or not privacy.is_paid(row))
	]
	if names:
		frappe.db.set_value("Booking", {"name": ["in", names]}, "erasure_status", "Erasing")
		frappe.db.commit()
	# the bookings of an earlier run that stopped half way (no request names them)
	names += frappe.get_all(
		"Booking",
		filters={
			"erasure_status": "Erasing",
			"erasure_request": ["is", "not set"],
			"name": ["not in", names or [""]],
		},
		pluck="name",
		limit=BATCH,
	)
	done = erasure.erase_bookings(names, None, now)
	return done


def _requests(now):
	"""Expire the links that were not used; delete the old request rows with their mails."""
	frappe.db.sql(
		"""update `tabBooking Data Request` set status = %s, email_hash = '', public_id = '', token_hash = ''
		where status = %s and expires_at < %s""",
		(privacy.EXPIRED, privacy.MAILED, now),
	)
	# a request whose bookings are still `Erasing` is never deleted (the sweep retries it); a Pending one has no expiry
	old = frappe.db.sql_list(
		"""select r.name from `tabBooking Data Request` r where r.expires_at < %s
		and not exists (select 1 from `tabBooking` b where b.erasure_request = r.name and b.erasure_status = 'Erasing')
		limit %s""",
		(privacy.request_cutoff(now), BATCH),
	)
	if old:
		erasure._delete_mail({"reference_doctype": "Booking Data Request", "reference_name": ["in", old]})
		frappe.db.delete("Booking Data Request", {"name": ["in", old]})
	frappe.db.commit()
	return len(old)


def _webhook_log(days):
	if not days or not frappe.db.table_exists("Webhook Request Log"):
		return 0
	cutoff = frappe.utils.add_to_date(frappe.utils.now_datetime(), days=-days)
	names = frappe.get_all(
		"Webhook Request Log",
		filters={"reference_document": ["like", "BKG-%"], "creation": ["<", cutoff]},
		pluck="name",
		limit=BATCH,
	)
	if names:
		frappe.db.delete("Webhook Request Log", {"name": ["in", names]})
		frappe.db.commit()
	return len(names)


def _mails_of_erased():
	"""Mails of erased bookings that had to stay while they were queued: gone once sent."""
	if not frappe.db.exists("Booking", {"erasure_status": "Erased"}):
		return 0
	names = frappe.db.sql_list(
		"""select eq.name from `tabEmail Queue` eq join `tabBooking` b on b.name = eq.reference_name
		where eq.reference_doctype = 'Booking' and b.erasure_status = 'Erased' and eq.status not in %s limit %s""",
		(erasure.PENDING_MAIL, BATCH),
	)
	if names:
		frappe.db.delete("Email Queue Recipient", {"parent": ["in", names]})
		frappe.db.delete("Email Queue", {"name": ["in", names]})
		frappe.db.commit()
	return len(names)


def purge_old_data(now=None):
	"""Run the four parts; returns their counts `{"erased", "requests", "webhooks", "mails"}`."""
	if not frappe.db.get_single_value("Booking Settings", "enabled"):
		return {}
	settings = frappe.get_cached_doc("Booking Settings")
	instant = booking_logic.to_db(now or datetime.now(UTC))
	counts = {
		"erased": _retention(instant, settings),
		"requests": _requests(instant),
		"webhooks": _webhook_log(settings.mail_body_retention_days or 0),
		"mails": _mails_of_erased(),
	}
	if any(count >= BATCH for count in counts.values()):
		frappe.enqueue(
			"foss_booking.privacy.jobs.purge_old_data",
			queue="long",
			job_id="foss_booking_purge_old_data",
			deduplicate=True,
		)
	return counts


def _alert_stuck(request):
	"""A confirmed erasure that is still not done after a day: tell the owner, once a day, through the attention mail of one
	of its bookings (the booker's data is still in the system)."""
	cache = frappe.cache()
	key = cache.make_key(f"foss_booking:erase_alert:{request}")
	if cache.incr(key) == 1:
		cache.expire(key, 24 * 3600)
		booking = frappe.db.get_value(
			"Booking", {"erasure_request": request, "erasure_status": "Erasing"}, "name"
		)
		if booking:
			from foss_booking.notify import send

			send.notify(booking, "attention")


def process_data_requests(now=None):
	"""Safety net: take up the requests that no job has finished (not touched for ten minutes): a recorded request, a
	request whose mail failed, a confirmed erasure that did not finish. Returns how many were taken up."""
	if not frappe.db.get_single_value("Booking Settings", "enabled"):
		return 0
	rows = frappe.get_all(
		"Booking Data Request",
		filters={"status": ["in", [privacy.PENDING, privacy.FAILED, privacy.USED, privacy.RUNNING]]},
		fields=["name", "kind", "status", "used_at", "modified"],
		order_by="modified",
		limit=BATCH,
	)
	cutoff = frappe.utils.add_to_date(
		frappe.utils.now_datetime(), minutes=-10
	)  # a job that is just running is left
	taken = 0
	for row in rows:
		if row.modified > cutoff:
			continue
		if (
			row.kind == privacy.ERASE
			and row.used_at
			and row.used_at < booking_logic.to_db(now or datetime.now(UTC)) - timedelta(days=1)
		):
			_alert_stuck(row.name)
		if row.status in (privacy.PENDING, privacy.FAILED) and not row.used_at:
			service.process_data_request(row.name, booking_logic.to_db(now) if now else None)
		elif row.kind == privacy.ERASE:  # confirmed (Used), running, or failed while erasing
			erasure.erase_booker(row.name, now)
		else:
			continue
		taken += 1
	return taken
