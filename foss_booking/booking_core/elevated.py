"""Run a few ERPNext inserts as Administrator on behalf of an approval, and put the request back afterwards. Only
`frappe.local` is used; the rules of the order are in `order.py`."""

from contextlib import contextmanager

import frappe

SESSION_STATE = (
	"cache",
	"form_dict",
	"jenv_restricted",
	"jenv_unrestricted",
	"role_permissions",
	"new_doc_templates",
	"user_perms",
)


@contextmanager
def unrestricted():
	"""The ERPNext documents of the order (Customer, Sales Order) are made on behalf of the approval, whoever approves:
	a Booking Manager without CRM or Selling rights must still get the order. ERPNext reads other documents (the Item,
	the Customer) with the session user's rights while it validates them, which a flag on the new document does not
	cover, so these inserts run as Administrator (their owner and modified_by are Administrator). `frappe.set_user`
	also wipes the request (form, session data, caches), so everything it touches is saved and put back, whatever
	happens inside."""
	local = frappe.local
	saved = {name: getattr(local, name, None) for name in SESSION_STATE}
	user, sid, data = local.session.user, local.session.sid, local.session.data
	frappe.set_user("Administrator")
	try:
		yield
	finally:
		for name, value in saved.items():
			setattr(local, name, value)
		local.session.user, local.session.sid, local.session.data = user, sid, data
