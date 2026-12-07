"""Online payment of an approved order (owner decision K3, variant B): the rules of when it is offered.

Payment is "configured" on a site only when ALL of these hold; otherwise the shop stays the plain request flow
(Quotation, approval, Sales Order, the owner invoices) with no Pay button and no error:

1. Webshop is installed and its shop (`enabled`) and its checkout (`enable_checkout`) are on;
2. the Payments app is installed;
3. this ERPNext has the portal payment path (`portal_payment_path`: `get_portal_payment_args` exists, ERPNext 15.126 and
   later); before it a customer needs the right to create a Payment Request, a stock Customer has none, so Pay cannot work;
4. ERPNext's `get_gateway_details` finds a Payment Gateway Account for the company (the account the payment will
   really be made through: the DEFAULT one, not `Webshop Settings.payment_gateway_account`) and the Payment Gateway
   of it has its settings record, found as the Payments app finds it (`get_payment_gateway_controller`): the record
   `gateway_settings` / `gateway_controller` when the controller is named, else the single record `<gateway> Settings`
   (Razorpay, PayPal, Paytm, Paymob: no controller) when that DocType exists. No call to a gateway is made.

The order page (`templates/pages/order.py`) and the approval mail (`order_link`) share ONE rule, `order_payable`: the
state of the order, `configured` and ERPNext's `get_amount` above zero. The page adds ERPNext's own `get_payment_details`
for the session of the customer (website permission); the mail has no customer session, so it adds that the page `order`
of this app is the one the site serves (it is not when Webshop was installed after this app: its page has no working Pay).
Needs a site: covered by `tests/integration/shop.py` (`kn`).
"""

from urllib.parse import quote

import frappe

CLOSED = ("Closed", "On Hold")


def portal_payment_path():
	"""Whether this ERPNext can take the payment of a portal customer: 15.126 and later have `get_portal_payment_args` in
	`make_payment_request`. Found by the function, not by a version string. Kept for the request."""
	if getattr(frappe.local, "fb_portal_payment", None) is None:
		try:
			from erpnext.accounts.doctype.payment_request.payment_request import (  # noqa: F401
				get_portal_payment_args,
			)

			frappe.local.fb_portal_payment = True
		except ImportError:
			frappe.local.fb_portal_payment = False
	return frappe.local.fb_portal_payment


def configured(company):
	"""Whether online payment is set up on this site for `company` (see the module text)."""
	apps = frappe.get_installed_apps()
	if "webshop" not in apps or "payments" not in apps or not portal_payment_path():
		return False
	if not all(
		frappe.db.get_single_value("Webshop Settings", field) for field in ("enabled", "enable_checkout")
	):
		return False
	from erpnext.accounts.doctype.payment_request.payment_request import get_gateway_details

	account = get_gateway_details(frappe._dict(company=company))
	if not account:
		return False
	gateway = frappe.db.get_value(
		"Payment Gateway", account.payment_gateway, ["gateway_settings", "gateway_controller"], as_dict=True
	)
	if not gateway:
		return False
	if gateway.gateway_controller:
		return bool(
			gateway.gateway_settings
			and frappe.db.exists(gateway.gateway_settings, gateway.gateway_controller)
		)
	return bool(frappe.db.exists("DocType", f"{account.payment_gateway} Settings"))  # a single-record gateway


def order_payable(doc):
	"""Whether `doc` may be paid online now: a submitted Sales Order that is not billed yet (and not closed or on hold)
	or a Sales Invoice with an outstanding amount, with ERPNext's `get_amount` above zero, on a site where payment is
	configured. Never a Quotation. The one rule of the order page and of the mail link."""
	if doc.docstatus != 1:
		return False
	if doc.doctype == "Sales Order":
		state = frappe.utils.flt(doc.per_billed) <= 0 and doc.status not in CLOSED
	elif doc.doctype == "Sales Invoice":
		state = frappe.utils.flt(doc.outstanding_amount) > 0
	else:
		return False
	if not (state and configured(doc.company)):
		return False
	from erpnext.accounts.doctype.payment_request.payment_request import get_amount

	return get_amount(doc) > 0


def order_page_app():
	"""The app whose page `order` the site serves: the route follows the installation order alone (the app installed
	last wins), `template_apps` changes templates, not routes."""
	from frappe.website.page_renderers.template_page import TemplatePage

	return getattr(TemplatePage("order"), "app", None)


def order_page_wins():
	"""Whether the page `order` of this app is the one the site serves. Kept for the request: the lookup walks the
	files of every app."""
	if getattr(frappe.local, "fb_order_page_wins", None) is None:
		frappe.local.fb_order_page_wins = order_page_app() == "foss_booking"
	return frappe.local.fb_order_page_wins


def order_link(name):
	"""The portal address of the Sales Order `name` where the customer pays, when it can be paid online now, else ''."""
	if not name:
		return ""
	try:
		if not order_payable(frappe.get_doc("Sales Order", name)):  # the rule of the page
			return ""
		if not order_page_wins():  # the page of Webshop has a dead Pay: no link to it
			return ""
	except Exception:  # noqa: BLE001 - the confirmation mail must go out without the link
		frappe.log_error(title="Booking: the payment link of the mail failed", message=frappe.get_traceback())
		return ""
	return frappe.utils.get_url(f"/orders/{quote(name)}")


def payer_email(doc, method=None):
	"""`before_insert` of a Payment Request: the portal payment of ERPNext drops the address of the payer and takes the
	owner of the order (the staff user who made it), and that address goes to the gateway as the payer. The customer
	who presses Pay is the session user. ERPNext 15.126 and later set the flag; the app offers no payment before that
	(`configured`)."""
	if doc.flags.portal_payment:
		doc.email_to = frappe.session.user
