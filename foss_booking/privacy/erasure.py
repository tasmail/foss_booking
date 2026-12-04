"""`erase_booker` (plan 5, 0a): the erasure of a booker's data, safe to run again. Needs a site: covered by
`tests/integration`.

Bookings are claimed first (`erasure_status = 'Erasing'`, `erasure_request` = the request, or none for the retention
job) and found by that mark afterwards, never by e-mail, so a crash loses none. The steps, each idempotent and in this
order: (0) cancel every future booking with the normal cancel code (cells released, mirror dropped, the cancellation is
mailed while the address is still there; a paid one also gets the Desk ToDo "refund needed"); the answers; the `Version`
rows; the mails, `Communication`, `Comment`, `Activity Log`, `Notification Log`, `Error Log` and `File` rows of the
booking and the Webhook Request Log rows that name it; the `Event` mirror (deleted or anonymised by the owner's
setting); the payment records; a Lead or Contact this app created; and LAST the booking row itself. A queued mail that is
not sent yet stays until it is (`purge_old_data` removes it then): the cancellation must still reach the booker.
Accounting documents (Sales Order, Sales Invoice, Payment Entry) are never touched.
"""

from datetime import datetime

import frappe
from frappe import _

from foss_booking.booking_core import erp, logic, service
from foss_booking.booking_core.errors import BookingError
from foss_booking.engine.tz import UTC
from foss_booking.privacy import logic as privacy

PENDING_MAIL = ("Not Sent", "Sending")
LINKED = (  # (doctype, the column that holds the booking's name, the column that holds the doctype or None)
	("Communication", "reference_name", "reference_doctype"),
	("Comment", "reference_name", "reference_doctype"),
	("Activity Log", "reference_name", "reference_doctype"),
	("Error Log", "reference_name", "reference_doctype"),
	("Notification Log", "document_name", "document_type"),
)


def claim(request, email_hash, paid_policy):
	"""Mark the bookings of an address that the owner's rules let go as `Erasing` for the request; returns their names
	(the ones marked before included, so a re-run finds them). A paid booking is left out under the policy
	`Do not erase paid bookings at all`."""
	rows = frappe.get_all(
		"Booking",
		filters={"booker_email_hash": email_hash, "erasure_status": "None"},
		fields=["name", "payment_status", "sales_order", "sales_invoice"],
	)
	mine = [row.name for row in rows if privacy.may_erase(row, paid_policy)]
	if mine:
		frappe.db.set_value(
			"Booking", {"name": ["in", mine]}, {"erasure_status": "Erasing", "erasure_request": request}
		)
		frappe.db.commit()
	return frappe.get_all("Booking", filters={"erasure_request": request}, pluck="name")


def _future(names, now):
	return frappe.get_all(
		"Booking",
		filters={"name": ["in", names], "status": ["in", privacy.FUTURE_STATUSES], "end_utc": [">", now]},
		fields=["name", "payment_status", "sales_order", "sales_invoice"],
	)


def _has_refund_todo(name):
	"""Whether the booking already has the refund ToDo (its description starts with the reserved marker); a staff
	ToDo about the booking is not one, whoever it is assigned to."""
	return bool(
		frappe.db.sql(
			"""select 1 from `tabToDo` where reference_type = 'Booking' and reference_name = %(name)s
			and left(ifnull(description, ''), %(size)s) = %(marker)s limit 1""",
			{"name": name, "size": len(privacy.REFUND_MARKER), "marker": privacy.REFUND_MARKER},
		)
	)


def _cancel_future(names, now):
	"""Step 0. A booking that cannot be cancelled (it moved on meanwhile) is simply redacted."""
	for row in _future(names, now):
		try:
			service.cancel_booking(row.name, by="Staff", reason=_("Erasure of the booker's data"))
		except BookingError:
			continue
		if privacy.is_paid(row) and not _has_refund_todo(row.name):
			frappe.get_doc(
				{
					"doctype": "ToDo",
					"description": f"{privacy.REFUND_MARKER} "
					+ _(privacy.MSG_REFUND).format(booking=row.name),
					"reference_type": "Booking",
					"reference_name": row.name,
					"role": "Booking Manager",  # who sees it; the keeper is the marker in the description
				}
			).insert(ignore_permissions=True)
		frappe.db.commit()


def _delete_mail(filters):
	"""Delete the sent (or failed) Email Queue rows that match; a row still to be sent is left for `purge_old_data`."""
	queue = frappe.get_all(
		"Email Queue", filters={**filters, "status": ["not in", PENDING_MAIL]}, pluck="name"
	)
	if queue:
		frappe.db.delete("Email Queue Recipient", {"parent": ["in", queue]})
		frappe.db.delete("Email Queue", {"name": ["in", queue]})
	return len(queue)


def _forget_deleted(doctype, names):
	"""`delete_doc` keeps a copy of what it deleted in `Deleted Document`; that copy would hold the booker's data."""
	if names:
		frappe.db.delete("Deleted Document", {"deleted_doctype": doctype, "deleted_name": ["in", names]})
		_forget_comments(doctype, names)


def _forget_comments(doctype, names):
	"""`delete_doc` leaves a "Deleted" Comment (its subject names the document) and the Comments on the document go with
	it; remove both."""
	frappe.db.delete("Comment", {"reference_doctype": doctype, "reference_name": ["in", names]})
	for name in names:
		frappe.db.delete(
			"Comment",
			{"comment_type": "Deleted", "reference_doctype": doctype, "subject": ["like", f"%{name}%"]},
		)


def _forget_copies(doctypes, text):
	"""Remove the copies of deleted documents whose data holds `text` (a booking name, an address), and the "Deleted"
	Comments on them. Deleting a Lead deletes its Contact too, and a cancelled booking drops its Event: those copies are
	found by what they contain."""
	found = frappe.get_all(
		"Deleted Document",
		filters={"deleted_doctype": ["in", doctypes], "data": ["like", f"%{text}%"]},
		fields=["name", "deleted_doctype", "deleted_name"],
	)
	for row in found:
		_forget_comments(row.deleted_doctype, [row.deleted_name])
	if found:
		frappe.db.delete("Deleted Document", {"name": ["in", [row.name for row in found]]})


def _delete_docs(doctype, names):
	for name in names:
		if frappe.db.exists(doctype, name):
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	_forget_deleted(doctype, names)


def _redact_event(booking):
	"""The mirror `Event`, by `event_mode_at_erasure` (delete or anonymise)."""
	event = frappe.db.get_value("Booking", booking, "event") or frappe.db.get_value(
		"Event", {"reference_doctype": "Booking", "reference_docname": booking}
	)
	if not event or not frappe.db.exists("Event", event):
		return
	if frappe.db.get_single_value("Booking Settings", "event_mode_at_erasure") == "Anonymise":
		frappe.db.set_value(
			"Event",
			event,
			{"subject": _("Booking"), "description": "", "location": ""},
			update_modified=False,
		)
		frappe.db.delete("Comment", {"reference_doctype": "Event", "reference_name": event})
		return
	frappe.db.set_value("Booking", booking, "event", event, update_modified=False)
	erp._drop(booking)
	frappe.db.delete("Comment", {"reference_doctype": "Event", "reference_name": event})
	_forget_deleted("Event", [event])


def _redact_payment(rows):
	for row in rows:
		if row.integration_request and frappe.db.exists("Integration Request", row.integration_request):
			frappe.db.set_value(
				"Integration Request",
				row.integration_request,
				{"data": "{}", "output": "{}", "error": ""},
				update_modified=False,
			)


def _other_documents(customer, names):
	"""True when something besides the bookings being erased (and their draft orders) still uses the Customer: another
	booking, an order that is not one of their drafts, an invoice, a quotation, a delivery or a payment."""
	if frappe.db.exists("Booking", {"customer": customer, "name": ["not in", names]}):
		return True
	drafts = frappe.get_all(
		"Booking", filters={"name": ["in", names], "customer": customer}, pluck="sales_order"
	)
	if frappe.db.exists(
		"Sales Order", {"customer": customer, "name": ["not in", [d for d in drafts if d] or [""]]}
	):
		return True
	if frappe.db.exists("Sales Order", {"customer": customer, "docstatus": ["!=", 0]}):
		return True
	for doctype in ("Sales Invoice", "Quotation", "Delivery Note"):
		if frappe.db.exists(doctype, {"customer": customer}):
			return True
	return bool(frappe.db.exists("Payment Entry", {"party_type": "Customer", "party": customer}))


def _erase_customers(rows, names):
	"""The Customer a booking CREATED (`created_customer`) holds the booker's name, e-mail and phone. When nothing else
	uses it, the draft Sales Orders, the Customer and its own Contacts are deleted. When it is shared (another booking
	or any order, invoice or payment of its own), the document stays and the personal data in it is anonymised. Runs
	BEFORE `_delete_party` (which clears the links of the bookings and deletes the Lead the Customer came from)."""
	if not frappe.db.table_exists("Customer"):
		return
	customers = {}
	for row in rows:
		if row.created_customer and row.customer and frappe.db.exists("Customer", row.customer):
			customers.setdefault(row.customer, []).append(row)
	for customer, owners in customers.items():
		address = owners[0].booker_email
		contacts = [
			c
			for c in frappe.get_all(
				"Dynamic Link",
				filters={"link_doctype": "Customer", "link_name": customer, "parenttype": "Contact"},
				pluck="parent",
			)
			if frappe.db.exists("Contact Email", {"parent": c, "email_id": address})
			and frappe.db.count("Dynamic Link", {"parent": c, "parenttype": "Contact"}) == 1
		]
		drafts = [o.sales_order for o in owners if o.sales_order]
		if not _other_documents(customer, names):
			for order in drafts:
				if frappe.db.exists("Sales Order", {"name": order, "docstatus": 0}):
					frappe.db.sql(
						"update `tabBooking` set sales_order = null where sales_order = %s", (order,)
					)
					_delete_docs("Sales Order", [order])
			frappe.db.sql("update `tabBooking` set customer = null where customer = %s", (customer,))
			_delete_docs("Contact", contacts)
			_delete_docs("Customer", [customer])
			continue
		_delete_docs("Contact", contacts)
		frappe.db.set_value(
			"Customer",
			customer,
			{"customer_name": privacy.ERASED, "email_id": None, "mobile_no": None, "lead_name": None},
			update_modified=False,
		)
		for order in drafts:
			frappe.db.set_value("Sales Order", order, "customer_name", privacy.ERASED, update_modified=False)
	for (
		customer,
		owners,
	) in customers.items():  # a Lead the Customer came from is deleted next: no dangling link
		frappe.db.sql("update `tabCustomer` set lead_name = null where name = %s", (customer,))


def _delete_party(rows, names):
	"""The Lead and the Contact this app made. The bookings link to them (`lead`, `contact`, `customer`), and Frappe refuses
	to delete a document that is linked, so the links of the bookings being erased are cleared FIRST, in the same
	transaction (a crash rolls both back and the next run finds the links again). A Lead or Contact that a booking that is
	NOT being erased (a paid one kept whole by the owner's rule) still links to is kept."""
	leads = sorted({row.lead for row in rows if row.created_lead and row.lead})
	contacts = {row.contact for row in rows if row.created_contact and row.contact}
	emails = [
		frappe.db.get_value("Lead", lead, "email_id") for lead in leads if frappe.db.exists("Lead", lead)
	]
	frappe.db.sql(
		"update `tabBooking` set lead = null, contact = null, customer = null where name in %s",
		(tuple(names),),
	)
	leads = [lead for lead in leads if not frappe.db.exists("Booking", {"lead": lead})]
	contacts = sorted(c for c in contacts if not frappe.db.exists("Booking", {"contact": c}))
	_delete_docs("Lead", leads)
	_delete_docs("Contact", contacts)
	for email in filter(
		None, emails
	):  # deleting a Lead deletes its Contact too; that copy and its comment hold the address
		_forget_copies(["Contact", "Address", "Lead"], email)


def erase_bookings(names, request=None, now=None):
	"""The steps for bookings that are already marked `Erasing`. Returns how many bookings were redacted."""
	if not names:
		return 0
	now = logic.to_db(now or datetime.now(UTC))
	_cancel_future(names, now)
	by = {"name": ["in", names]}
	rows = frappe.get_all(
		"Booking",
		filters={**by, "erasure_status": "Erasing"},
		fields=[
			"name",
			"payment_status",
			"sales_order",
			"sales_invoice",
			"integration_request",
			"lead",
			"contact",
			"created_lead",
			"created_contact",
			"customer",
			"created_customer",
			"booker_email",
		],
	)
	names = [row.name for row in rows]
	if not names:
		return 0
	frappe.db.sql(
		"update `tabBooking Answer` set value = '' where parenttype = 'Booking' and parent in %s",
		(tuple(names),),
	)
	frappe.db.delete("Version", {"ref_doctype": "Booking", "docname": ["in", names]})
	_delete_mail({"reference_doctype": "Booking", "reference_name": ["in", names]})
	if request:
		_delete_mail({"reference_doctype": "Booking Data Request", "reference_name": request})
	# files first: removing one leaves a Comment with its file name on the booking, which the loop below removes
	_delete_docs(
		"File",
		frappe.get_all(
			"File",
			filters={"attached_to_doctype": "Booking", "attached_to_name": ["in", names]},
			pluck="name",
		),
	)
	communications = frappe.get_all(
		"Communication",
		filters={"reference_doctype": "Booking", "reference_name": ["in", names]},
		pluck="name",
	)
	if communications:  # the rows of the child table are not deleted with their parent by a plain delete
		frappe.db.delete("Communication Link", {"parent": ["in", communications]})
	for doctype, name_column, type_column in LINKED:
		frappe.db.delete(doctype, {name_column: ["in", names], type_column: "Booking"})
	# free-text ToDos of the staff about the booking; only the refund ToDo of this module (no personal data), whose
	# description starts with the reserved marker, is kept - a role on a ToDo does not keep it
	frappe.db.sql(
		"""delete from `tabToDo` where reference_type = 'Booking' and reference_name in %(names)s
		and left(ifnull(description, ''), %(size)s) != %(marker)s""",
		{"names": tuple(names), "size": len(privacy.REFUND_MARKER), "marker": privacy.REFUND_MARKER},
	)
	if frappe.db.table_exists("Webhook Request Log"):
		frappe.db.delete("Webhook Request Log", {"reference_document": ["in", names]})
	for name in names:
		_redact_event(name)
		_forget_copies(
			["Event"], name
		)  # the mirror of a booking that was cancelled (dropped) or erased above
	_redact_payment(rows)
	_erase_customers(rows, names)
	_delete_party(rows, names)
	frappe.db.commit()
	keep_by_law = bool(frappe.db.get_single_value("Booking Settings", "keep_by_law"))
	for row in rows:  # LAST: the booking itself
		frappe.db.set_value(
			"Booking", row.name, privacy.redaction(keep_by_law, privacy.is_paid(row)), update_modified=False
		)
	frappe.db.commit()
	return len(rows)


def erase_booker(request_name, now=None):
	"""The job of an erase request that was confirmed: claim the bookings of its address, erase them, finish the request.
	Safe to run again; a request that is Done does nothing."""
	lock = f"fbp:{request_name}"  # one job per request at a time; a second one finds it taken and leaves
	if not frappe.db.sql("select get_lock(%s, 0)", (lock,))[0][0]:
		return 0
	try:
		return _erase_booker_locked(request_name, now)
	finally:
		frappe.db.sql("select release_lock(%s)", (lock,))


def _erase_booker_locked(request_name, now):
	req = frappe.get_doc("Booking Data Request", request_name, for_update=True)
	if req.kind != privacy.ERASE or req.status not in (privacy.USED, privacy.RUNNING, privacy.FAILED):
		frappe.db.rollback()
		return 0
	req.status = privacy.RUNNING
	req.save(ignore_permissions=True)
	frappe.db.commit()
	try:
		policy = frappe.db.get_single_value("Booking Settings", "paid_bookings_retention")
		names = claim(request_name, req.email_hash, policy) if req.email_hash else []
		if not names:
			names = frappe.get_all("Booking", filters={"erasure_request": request_name}, pluck="name")
		count = erase_bookings(names, request_name, now)
	except Exception as error:  # noqa: BLE001 - the sweep retries a Failed request; log the kind only
		frappe.db.rollback()
		frappe.log_error(title="Booking: erasure failed", message=f"{request_name} {type(error).__name__}")
		frappe.db.set_value("Booking Data Request", request_name, "status", privacy.FAILED)
		frappe.db.commit()
		return 0
	frappe.db.set_value(
		"Booking Data Request",
		request_name,
		{"status": privacy.DONE, "email_hash": "", "public_id": "", "token_hash": ""},
	)
	frappe.db.commit()
	return count
