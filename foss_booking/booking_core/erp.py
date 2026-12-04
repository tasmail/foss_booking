"""The ERPNext link of a confirmed booking (plan 0a): the customer and the contact of the booker, a Lead when
`create_lead` is on, and ONE `Event` that mirrors the booking on the Desk calendar. Runs after the commit that
confirmed the booking and only when ERPNext is installed (checked at run time). Every entry point is guarded: a
failure is logged, sets `Booking.erp_link_failed` and never loses the booking.

The Event is created with `send_reminder = 0`, no Google sync and participants without an e-mail address, so it sends
no mail of its own. Needs a site: covered by `tests/integration`.
"""

from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime

from foss_booking.booking_core import logic


def erpnext_installed():
	return "erpnext" in frappe.get_installed_apps()


def _failed(name):
	frappe.db.rollback()
	frappe.log_error(
		title="Booking: ERPNext link failed",
		message=f"{name}\n{frappe.get_traceback()}",
		reference_doctype="Booking",
		reference_name=name,
	)
	frappe.db.set_value("Booking", name, "erp_link_failed", 1, update_modified=False)
	frappe.db.commit()


def _guarded(name, work):
	if not erpnext_installed():
		return
	try:
		work(name)
		frappe.db.commit()
	except Exception:  # noqa: BLE001 - whatever fails here must never lose the booking
		_failed(name)


def find_party(email):
	"""`(contact, customer)` of the address: a Contact with this e-mail, preferring one linked to a Customer."""
	rows = frappe.db.sql(
		"""select c.name as contact, dl.link_name as customer from `tabContact Email` ce
		join `tabContact` c on c.name = ce.parent
		left join `tabDynamic Link` dl on dl.parent = c.name and dl.parenttype = 'Contact'
			and dl.link_doctype = 'Customer'
		where ce.email_id = %s order by (dl.link_name is null), c.modified desc""",
		(email,),
		as_dict=True,
	)
	return (rows[0].contact, rows[0].customer) if rows else (None, None)


def _ensure_lead(doc):
	"""Find the Lead of the address or create it. Returns `(lead, created, contact the Lead made or None)`."""
	existing = frappe.db.get_value("Lead", {"email_id": doc.booker_email})
	if existing:
		return existing, False, None
	lead = frappe.get_doc(
		{
			"doctype": "Lead",
			"first_name": doc.booker_name,
			"email_id": doc.booker_email,
			"mobile_no": doc.booker_phone or None,
		}
	)
	lead.insert(ignore_permissions=True)
	made = getattr(lead, "contact_doc", None)
	return lead.name, True, made.name if made else None


def _system_zone():
	zone = frappe.db.get_single_value("System Settings", "time_zone")
	return ZoneInfo(zone or frappe.get_cached_doc("Booking Settings").business_time_zone)


def _local(value, zone):
	"""A naive UTC datetime as the naive wall-clock datetime of the system zone (what Event stores)."""
	return get_datetime(value).replace(tzinfo=ZoneInfo("UTC")).astimezone(zone).replace(tzinfo=None)


def _event_values(doc):
	zone = _system_zone()
	title = frappe.db.get_value("Booking Event Type", doc.event_type, "title")
	color = frappe.db.get_value("Booking Event Type", doc.event_type, "color")
	return {
		"subject": f"{title}: {doc.booker_name}",
		"starts_on": _local(doc.start_utc, zone),
		"ends_on": _local(doc.end_utc, zone),
		"location": (doc.location_snapshot or "")[:140],
		"color": color or None,
	}


def _sync_event(doc):
	"""Create the ONE Event of the booking, or move the one that exists. Returns its name."""
	values = _event_values(doc)
	if doc.event and frappe.db.exists("Event", doc.event):
		event = frappe.get_doc("Event", doc.event)
		event.update(values)
		event.save(ignore_permissions=True)
		return event.name
	from foss_booking.booking_core.service import participants

	event = frappe.get_doc(
		{
			"doctype": "Event",
			**values,
			"event_type": "Public",
			"send_reminder": 0,
			"sync_with_google_calendar": 0,
			"reference_doctype": "Booking",
			"reference_docname": doc.name,
			"owner": "Administrator",
			"event_participants": [
				{"reference_doctype": "Booking Specialist", "reference_docname": name}
				for name, _seat in participants(doc.name)
			],
		}
	)
	event.insert(ignore_permissions=True)
	frappe.db.set_value("Booking Specialist Row", {"parent": doc.name}, "event", event.name)
	return event.name


def _link(name):
	doc = frappe.get_doc("Booking", name, for_update=True)
	if (
		doc.status != logic.CONFIRMED
	):  # cancelled (or moved on) while this ran: no mirror, and drop a stale one
		return _drop(name) if doc.event else None
	changes = {"erp_link_failed": 0}
	contact, customer = find_party(doc.booker_email)
	if contact and not doc.contact:
		changes["contact"] = contact
	if customer and not doc.customer:
		changes["customer"] = customer
	elif not customer and not doc.lead and frappe.get_cached_doc("Booking Settings").create_lead:
		lead, created, made = _ensure_lead(doc)
		changes["lead"] = lead
		changes["created_lead"] = int(created)
		if made and not doc.contact:
			changes.update(contact=made, created_contact=1)
	changes["event"] = _sync_event(doc)
	frappe.db.set_value("Booking", name, changes, update_modified=False)


def finalize_confirmation(name):
	"""After the commit that made the booking Confirmed: customer, contact, Lead and the Event mirror; a rental also gets
	its draft Sales Order (`order.finalize`)."""
	from foss_booking.booking_core import order

	_guarded(name, _link)
	order.finalize(name)


def _move(name):
	doc = frappe.get_doc("Booking", name, for_update=True)  # the status is read under the lock
	if doc.status == logic.CONFIRMED:
		frappe.db.set_value("Booking", name, "event", _sync_event(doc), update_modified=False)
	elif doc.event:
		_drop(name)


def sync_mirror(name):
	"""After a reschedule: move the Event of the booking."""
	_guarded(name, _move)


def _drop(name):
	event = frappe.db.get_value("Booking", name, "event")
	if event:
		frappe.db.set_value("Booking", name, "event", None, update_modified=False)
		frappe.db.set_value("Booking Specialist Row", {"parent": name}, "event", None)
		frappe.delete_doc("Event", event, ignore_permissions=True, force=True)


def drop_mirror(name):
	"""After a cancel: delete the Event of the booking."""
	_guarded(name, _drop)
