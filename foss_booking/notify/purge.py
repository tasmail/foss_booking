"""The scheduler job `purge_mail_bodies` (plan 5): our stored mails carry live links (a confirm or manage token), so
the `Email Queue` rows of the bookings, with their recipient rows, are deleted `mail_body_retention_days` after their
last change (0 = keep). Mails that were sent are already redacted by Frappe when it supports
`redact_message_after_send`; this job removes everything, sent or not, once it is old, in batches. Needs a site:
covered by `tests/integration`.
"""

import frappe

from foss_booking.notify import content

BATCH = 500


def purge_mail_bodies(now=None):
	"""Delete the old mails of bookings; returns how many `Email Queue` rows were deleted. `now` is a naive or aware
	datetime (tests). A full batch queues the next run."""
	days = frappe.get_cached_doc("Booking Settings").mail_body_retention_days
	# `modified` is a wall-clock time of the SYSTEM zone: compare with the system "now", never with UTC
	cutoff = content.purge_cutoff(
		frappe.utils.get_datetime(now) if now else frappe.utils.now_datetime(), days
	)
	if cutoff is None:
		return 0
	names = frappe.db.sql_list(
		"""select name from `tabEmail Queue` where reference_doctype = 'Booking' and modified < %s
		and status not in %s order by modified limit %s""",
		(cutoff, content.PURGE_KEEP_STATUSES, BATCH),
	)
	if not names:
		return 0
	frappe.db.delete("Email Queue Recipient", {"parent": ["in", names]})
	frappe.db.delete("Email Queue", {"name": ["in", names]})
	frappe.db.commit()
	if len(names) == BATCH:
		frappe.enqueue(
			"foss_booking.notify.purge.purge_mail_bodies",
			queue="long",
			job_id="foss_booking_purge_mail_bodies",
			deduplicate=True,
		)
	return len(names)
