"""The portal page of an order, `/orders/<name>`, with a working "Pay" (owner decision K3, variant B).

The page is the one of Webshop (or of ERPNext, on a site without Webshop) plus, only when online payment is
configured (`foss_booking.payment`), ERPNext's own payment form: a POST with the session's CSRF token to
`make_payment_request`. Webshop draws "Pay" as a plain link (GET) and ERPNext's endpoint is POST-only, so Webshop's own
"Pay" never works on a current v15: its link is switched off here. A site without Webshop gets the page of ERPNext as it
is (that page draws its own form). With payment not configured the page is the plain order page, with ONE difference when
Webshop's checkout is on: `enabled_checkout` is False, so the base page loses its dead GET link and its loyalty-points
panel (for every Sales Order and Sales Invoice, plain goods orders included; the panel shows an input only for a customer
with a loyalty program and its script rewrites the same GET link, so it could never work either). The owner accepts that (K3). With Webshop's checkout off the page is the base page byte for byte.

Our page replaces the page of Webshop only while this app is installed AFTER Webshop (`install.check_cart_templates`).
"""

import importlib

import frappe

from foss_booking import payment


def get_context(context):
	app = "webshop" if "webshop" in frappe.get_installed_apps() else "erpnext"
	importlib.import_module(f"{app}.templates.pages.order").get_context(context)
	context.order_base_template = f"{app}/templates/pages/order.html"
	if app == "webshop":
		_offer_payment(context)


def _offer_payment(context):
	context.enabled_checkout = False  # Webshop's GET link is refused by the POST-only endpoint
	from erpnext.templates.pages.order import get_payment_details

	try:
		if not payment.order_payable(context.doc):
			return
		show, amount = get_payment_details(context.doc)
		if show:
			from frappe.sessions import get_csrf_token
			from frappe.utils import fmt_money

			from foss_booking.pages.render import asset_url

			context.pay_form = True
			context.pay_amount = fmt_money(amount, currency=context.doc.currency)
			context.csrf_token = get_csrf_token()
			context.pay_script = asset_url("js/order_pay.js")  # versioned, as the booking pages' scripts
	except Exception:  # noqa: BLE001 - the order page must stay: no Pay is the plain page
		frappe.log_error(
			title="Booking: the Pay button of the order page failed", message=frappe.get_traceback()
		)
