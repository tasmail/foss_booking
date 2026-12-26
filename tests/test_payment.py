"""Online payment of an approved order (K3, variant B), without a site: when Pay is offered (`payment.py`), the order
page (`templates/pages/order.py` and `.html`), the payer's address of the Payment Request, the link of the approval
mail and the check of the page route.

The fakes transcribe what the code runs against (ERPNext 15.128, Webshop a355cda): ERPNext's `get_payment_details`,
`get_amount` and `get_gateway_details`, the context of the two order pages and the way each of them draws Pay. The
payment itself (POST, gateway, Payment Entry) runs on a site: `tests/integration/shop.py`, scenario `kn`.
Set UPDATE_GOLDEN=1 to rewrite the golden pages after a wanted change."""

import importlib
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import jinja2
import pytest
from mail_sample import Mail, sample_mail
from strings import PACKAGE

from foss_booking import hooks, payment
from foss_booking.notify import wording

GOLDEN = Path(__file__).parent / "golden" / "order"
PAY_URL = "/api/method/erpnext.accounts.doctype.payment_request.payment_request.make_payment_request"
WEBSHOP_BASE = "webshop/templates/pages/order.html"
ERPNEXT_BASE = "erpnext/templates/pages/order.html"


class Dict(dict):
	"""`frappe._dict`: attributes are items, a missing one is None."""

	__getattr__ = dict.get

	def __setattr__(self, name, value):
		self[name] = value


def order(doctype="Sales Order", **values):
	found = {
		"name": "SAL-ORD-1",
		"doctype": doctype,
		"docstatus": 1,
		"status": "To Deliver and Bill",
		"company": "Z",
		"currency": "UAH",
		"grand_total": 1200,
		"rounded_total": 0,
		"advance_paid": 0,
		"per_billed": 0,
		"outstanding_amount": 0,
		"party_account_currency": "UAH",
		"conversion_rate": 1,
	}
	if doctype == "Sales Invoice":
		found.update(name="SINV-1", status="Unpaid", per_billed=100, outstanding_amount=1200)
	return Dict(found, **values)


class Site:
	"""A configured site: Webshop with checkout on, Payments, one default Payment Gateway Account whose gateway has its
	settings record. A test changes one thing."""

	def __init__(self):
		self.apps = ["frappe", "erpnext", "payments", "webshop", "foss_booking"]
		self.webshop = {"enabled": 1, "enable_checkout": 1}
		self.accounts = [
			Dict(
				name="WayForPay - UAH - Z",
				payment_gateway="WayForPay-Test",
				payment_account="Acc",
				message="",
				is_default=1,
				company="Z",
			)
		]
		self.gateways = {
			"WayForPay-Test": Dict(gateway_settings="WayForPay Settings", gateway_controller="Test")
		}
		self.records = {("WayForPay Settings", "Test")}
		self.permitted = True
		self.doc = order()
		self.page_winner = "foss_booking"  # the app whose page `order` the site serves
		self.page_lookups = 0


class Db:
	def __init__(self, site):
		self.site = site

	def get_single_value(self, doctype, field):
		assert doctype == "Webshop Settings"
		return self.site.webshop.get(field)

	def get_value(self, doctype, name, fields, as_dict=False):
		assert doctype == "Payment Gateway" and as_dict
		found = self.site.gateways.get(name)
		return Dict({field: found.get(field) for field in fields}) if found else None

	def exists(self, doctype, name):
		return (doctype, name) in self.site.records


def get_amount(doc):
	"""`payment_request.get_amount` of ERPNext 15.128, the two doctypes the portal pays."""
	if doc.doctype == "Sales Order":
		total = (doc.rounded_total or doc.grand_total) - doc.advance_paid
	else:
		total = doc.outstanding_amount
	return round(total, 2) if total > 0 else 0


def install_fakes(monkeypatch, frappe, site):
	"""`frappe`, ERPNext, Webshop and Payments as the code meets them."""
	monkeypatch.setattr(frappe, "db", Db(site), raising=False)
	monkeypatch.setattr(frappe, "get_installed_apps", lambda: site.apps)
	monkeypatch.setattr(frappe, "_dict", Dict, raising=False)
	monkeypatch.setattr(frappe, "log_error", lambda **kwargs: frappe.logged.append(kwargs), raising=False)
	monkeypatch.setattr(frappe, "get_traceback", lambda: "traceback", raising=False)
	frappe.logged = []
	frappe.session.user = "customer@example.com"
	utils = types.ModuleType("frappe.utils")
	utils.flt = lambda value, precision=None: float(value or 0)
	utils.get_url = lambda path="": f"https://shop.example{path}"
	utils.fmt_money = lambda amount, currency=None: f"{amount:,.2f} {currency}"
	utils.get_datetime = lambda value: value
	sessions = types.ModuleType("frappe.sessions")
	sessions.get_csrf_token = lambda: "csrf-of-the-session"
	monkeypatch.setattr(frappe, "utils", utils, raising=False)
	monkeypatch.setitem(sys.modules, "frappe.utils", utils)
	monkeypatch.setitem(sys.modules, "frappe.sessions", sessions)
	render = types.ModuleType("foss_booking.pages.render")  # the real one needs the website of frappe
	render.asset_url = lambda name: f"/assets/foss_booking/{name}?v=0123456789"
	monkeypatch.setitem(sys.modules, "foss_booking.pages.render", render)

	def get_gateway_details(args):
		wanted = args.get("payment_gateway_account", {"is_default": 1, "company": args.company})
		for default_only in (wanted, {"is_default": 1}):
			for account in site.accounts:
				if all(account.get(key) == value for key, value in default_only.items()):
					return Dict({key: account[key] for key in ("name", "payment_gateway", "payment_account")})
		return None

	request = types.ModuleType("erpnext.accounts.doctype.payment_request.payment_request")
	request.get_gateway_details = get_gateway_details
	request.get_amount = get_amount
	request.get_portal_payment_args = lambda doctype, docname, submit_doc: None  # ERPNext 15.126 and later

	def get_payment_details(doc):
		if (
			"payments" not in site.apps
			or doc.doctype not in ("Sales Order", "Sales Invoice")
			or doc.docstatus != 1
			or not site.permitted
		):
			return False, 0
		amount = get_amount(doc)
		return (True, amount) if amount > 0 else (False, 0)

	def erpnext_context(context):
		if not site.permitted:
			raise frappe.PermissionError
		context.no_cache = 1
		context.doc = site.doc
		context.show_pay_button, context.pay_amount = get_payment_details(site.doc)
		if context.show_pay_button:
			context.csrf_token = "csrf-of-the-session"

	def webshop_context(context):
		if not site.permitted:
			raise frappe.PermissionError
		context.no_cache = 1
		context.doc = site.doc
		context.enabled_checkout = site.webshop.get("enable_checkout")

	erpnext_page = types.ModuleType("erpnext.templates.pages.order")
	erpnext_page.get_context, erpnext_page.get_payment_details = erpnext_context, get_payment_details
	webshop_page = types.ModuleType("webshop.templates.pages.order")
	webshop_page.get_context = webshop_context

	class TemplatePage:
		def __init__(self, path):
			assert path == "order"
			site.page_lookups += 1
			self.app = site.page_winner

	routes = types.ModuleType("frappe.website.page_renderers.template_page")
	routes.TemplatePage = TemplatePage
	monkeypatch.setattr(frappe.local, "fb_order_page_wins", None, raising=False)  # the cache of a request
	for module in (request, erpnext_page, webshop_page, routes):
		monkeypatch.setitem(sys.modules, module.__name__, module)
	return SimpleNamespace(erpnext=erpnext_page, webshop=webshop_page, request=request)


@pytest.fixture
def site(frappe, monkeypatch):
	one = Site()
	one.fakes = install_fakes(monkeypatch, frappe, one)
	one.frappe = frappe
	return one


def page_module():
	return importlib.import_module("foss_booking.templates.pages.order")


def context_of(site):
	context = Dict()
	page_module().get_context(context)
	return context


# --- the pages as the two apps draw them: a minimal transcription of where each puts Pay --------------------------

WEBSHOP_PAGE = (
	"{% block header_actions %}{% if enabled_checkout %}"
	f'<a href="{PAY_URL}?dn={{{{ doc.name }}}}&dt={{{{ doc.doctype }}}}" id="pay-for-order">Pay</a>'
	"{% endif %}{% endblock %}\n"
	"{% block page_content %}<div>WEBSHOP ORDER {{ doc.name }}</div>"
	'{% if enabled_checkout %}<div class="loyalty-panel"></div>{% endif %}{% endblock %}\n'
)
ERPNEXT_PAGE = (
	"{% block header_actions %}{% if show_pay_button %}"
	f'<form action="{PAY_URL}" method="post"><button id="pay-for-order">Pay {{{{ pay_amount }}}}</button></form>'
	"{% endif %}{% endblock %}\n"
	"{% block page_content %}<div>ERPNEXT ORDER {{ doc.name }}</div>{% endblock %}\n"
)


def render(template, **context):
	env = jinja2.Environment(
		loader=jinja2.DictLoader(
			{
				"ours": (PACKAGE / "templates" / "pages" / "order.html").read_text(encoding="utf-8"),
				WEBSHOP_BASE: WEBSHOP_PAGE,
				ERPNEXT_BASE: ERPNEXT_PAGE,
			}
		)
	)
	env.globals["_"] = lambda message, lang=None, context=None: message
	return env.get_template(template).render(**context)


def drawn(site):
	"""The page of our template for the context our controller makes."""
	context = context_of(site)
	return context, render("ours", **context)


# --- when Pay is offered: the state matrix ---------------------------------------------------------------------


def settings(**values):
	return lambda site: site.webshop.update(values)


def no_default(site):
	site.accounts[0].is_default = 0


def no_settings_record(site):
	site.records.clear()


def no_controller(site):
	site.gateways["WayForPay-Test"].gateway_controller = None


def single_record_gateway(site):
	"""Razorpay, PayPal, Paytm, Paymob: no settings link, no controller; Payments takes `<gateway> Settings`."""
	site.gateways["WayForPay-Test"].update(gateway_settings=None, gateway_controller=None)
	site.records.add(("DocType", "WayForPay-Test Settings"))


def drop_payments(site):
	site.apps.remove("payments")


def set_doc(doc):
	return lambda site: setattr(site, "doc", doc)


OFFERED = [
	("a Sales Order that is not billed", lambda site: None),
	("a Sales Order partly paid in advance", set_doc(order(advance_paid=200))),
	("a Sales Invoice with an outstanding amount", set_doc(order("Sales Invoice"))),
	("a single-record gateway (no controller, its Settings DocType exists)", single_record_gateway),
]
NOT_OFFERED = [
	("checkout of Webshop off", settings(enable_checkout=0)),
	("the shop of Webshop off", settings(enabled=0)),
	("no Payments app", drop_payments),
	("no default Payment Gateway Account", no_default),
	("a gateway account whose gateway has no settings record", no_settings_record),
	("a gateway with no controller named and no Settings DocType of its name", no_controller),
	("a Sales Order that is invoiced", set_doc(order(per_billed=100))),
	("a Sales Order that is partly invoiced", set_doc(order(per_billed=40))),
	("a Sales Order that is Closed", set_doc(order(status="Closed"))),
	("a Sales Order that is On Hold", set_doc(order(status="On Hold"))),
	("a Sales Order paid in full in advance", set_doc(order(advance_paid=1200))),
	("a Sales Order that is only a draft", set_doc(order(docstatus=0))),
	("a Sales Invoice with nothing outstanding", set_doc(order("Sales Invoice", outstanding_amount=0))),
	("a Quotation", set_doc(order("Quotation"))),
	("a Delivery Note", set_doc(order("Delivery Note"))),
]


@pytest.mark.parametrize(("label", "change"), OFFERED, ids=[label for label, _ in OFFERED])
def test_pay_is_offered_on_a_configured_site(site, label, change):
	change(site)
	context, html = drawn(site)

	assert context.pay_form is True and context.enabled_checkout is False
	assert context.csrf_token == "csrf-of-the-session" and context.order_base_template == WEBSHOP_BASE
	assert html.count('id="pay-for-order"') == 1 and "<form" in html
	assert f"{PAY_URL}?" not in html  # never the GET link of Webshop


@pytest.mark.parametrize(("label", "change"), NOT_OFFERED, ids=[label for label, _ in NOT_OFFERED])
def test_pay_is_not_offered_when_one_thing_is_missing(site, label, change):
	change(site)
	context, html = drawn(site)

	assert not context.pay_form and context.enabled_checkout is False
	assert "pay-for-order" not in html and PAY_URL not in html and "<form" not in html
	assert "WEBSHOP ORDER" in html and site.frappe.logged == []  # the plain order page, no error
	assert html == render(
		WEBSHOP_BASE, **{**context, "enabled_checkout": False}
	)  # nothing is added to the base page


def webshop_page(site):
	"""The page of Webshop alone, as Webshop's own controller would draw it on this site."""
	alone = Dict()
	site.fakes.webshop.get_context(alone)
	return render(WEBSHOP_BASE, **alone)


@pytest.mark.parametrize(("label", "change"), NOT_OFFERED, ids=[label for label, _ in NOT_OFFERED])
def test_the_plain_page_equals_the_base_page_only_while_webshops_checkout_is_off(site, label, change):
	change(site)
	base = webshop_page(site)
	_, html = drawn(site)

	if site.webshop[
		"enable_checkout"
	]:  # K3: the dead GET link and the loyalty-points panel of the base page are gone
		assert "pay-for-order" in base and "loyalty-panel" in base
		assert "pay-for-order" not in html and "loyalty-panel" not in html and html != base
	else:
		assert html == base


def test_when_the_route_belongs_to_webshop_the_page_of_webshop_is_the_base(site):
	"""`template_apps` lists this app first but Webshop was installed later: Webshop's controller (no
	`order_base_template`) with OUR template. It must not fail: the base is the page of Webshop, no Pay form."""
	alone = Dict()
	site.fakes.webshop.get_context(alone)

	assert "order_base_template" not in alone
	assert render("ours", **alone) == render(WEBSHOP_BASE, **alone)
	assert "WEBSHOP ORDER" in render("ours", **alone) and "<form" not in render("ours", **alone)


def test_the_amount_is_the_whole_outstanding_amount_of_the_order(site):
	site.doc = order(advance_paid=200, rounded_total=1300)
	context, html = drawn(site)

	assert context.pay_amount == "1,100.00 UAH" and "Pay 1,100.00 UAH" in html


def test_a_customer_who_may_not_see_the_order_gets_the_refusal_of_the_page(site):
	site.permitted = False

	with pytest.raises(site.frappe.PermissionError):
		context_of(site)


def test_a_failure_of_the_payment_check_leaves_the_plain_page_and_is_logged(site, monkeypatch):
	def broken(company):
		raise RuntimeError("gateway table is gone")

	monkeypatch.setattr(payment, "configured", broken)
	context, html = drawn(site)

	assert not context.pay_form and "pay-for-order" not in html and "WEBSHOP ORDER" in html
	assert [entry["title"] for entry in site.frappe.logged] == [
		"Booking: the Pay button of the order page failed"
	]


def test_the_page_of_a_site_with_pay_on_and_off_is_the_golden_page(site):
	pages = {}
	pages["pay-on"] = drawn(site)[1]
	site.webshop["enable_checkout"] = 0
	pages["pay-off"] = drawn(site)[1]
	for name, html in pages.items():
		path = GOLDEN / f"{name}.html"
		if os.environ.get("UPDATE_GOLDEN"):
			path.parent.mkdir(parents=True, exist_ok=True)
			path.write_text(html, encoding="utf-8")
		assert html == path.read_text(encoding="utf-8"), name
	assert "csrf-of-the-session" in pages["pay-on"] and "pay-for-order" not in pages["pay-off"]


def test_the_form_is_the_post_of_erpnext_with_the_token_of_the_session(site):
	_, html = drawn(site)
	form = html[html.index("<form") : html.index("</form>")]

	assert f'action="{PAY_URL}"' in form and 'method="post"' in form
	for name, value in (
		("csrf_token", "csrf-of-the-session"),
		("dn", "SAL-ORD-1"),
		("dt", "Sales Order"),
		("submit_doc", "1"),
		("order_type", "Shopping Cart"),
	):
		assert f'<input type="hidden" name="{name}" value="{value}">' in form, name
	assert (
		'<button type="submit" class="btn btn-primary btn-sm" id="pay-for-order">Pay 1,200.00 UAH</button>'
		in form
	)


def test_a_value_of_the_order_is_escaped_in_the_form(site):
	site.doc = order(name='SAL"><script>')
	_, html = drawn(site)
	form = html[html.index("<form") : html.index("</form>")]

	assert "<script>" not in form and form.count("&#34;&gt;&lt;script&gt;") == 1


# --- a site without Webshop: the page of ERPNext, nothing added -------------------------------------------------


def no_webshop(site):
	site.apps[:] = ["frappe", "erpnext", "payments", "foss_booking"]

	def refuse(context):
		raise AssertionError("Webshop is not installed")

	site.fakes.webshop.get_context = refuse


@pytest.mark.parametrize("payments", [True, False], ids=["with Payments", "without Payments"])
def test_without_webshop_the_page_is_the_page_of_erpnext(site, payments):
	no_webshop(site)
	if not payments:
		site.apps.remove("payments")
	context, html = drawn(site)
	alone = Dict()
	site.fakes.erpnext.get_context(alone)

	assert context.order_base_template == ERPNEXT_BASE
	assert {key: value for key, value in context.items() if key != "order_base_template"} == alone
	assert html == render(ERPNEXT_BASE, **alone)  # byte for byte, also the form of ERPNext, drawn once
	assert html.count("pay-for-order") == (1 if payments else 0) and "ERPNEXT ORDER" in html


def test_without_webshop_an_unconfigured_site_adds_no_check_of_its_own(site, monkeypatch):
	no_webshop(site)
	monkeypatch.setattr(payment, "configured", lambda company: pytest.fail("no check without Webshop"))

	drawn(site)


# --- the rules in one place -------------------------------------------------------------------------------------


def test_a_quotation_is_never_payable_whatever_the_site(site):
	assert payment.order_payable(order("Quotation")) is False
	assert payment.order_payable(order()) is True


def test_a_site_without_webshop_or_payments_is_not_configured(site):
	assert payment.configured("Z") is True
	site.apps.remove("webshop")
	assert payment.configured("Z") is False
	site.apps.append("webshop")
	site.apps.remove("payments")
	assert payment.configured("Z") is False


def test_the_default_account_of_another_company_is_what_erpnext_charges_so_it_counts(site):
	site.accounts[0].company = "Other"

	assert payment.configured("Z") is True  # get_gateway_details falls back to any default account


# --- the portal payment path of ERPNext: without it Pay cannot work for a customer ------------------------------


def no_portal_path(site):
	"""ERPNext before 15.126: `make_payment_request` has no `get_portal_payment_args`."""
	delattr(site.fakes.request, "get_portal_payment_args")


@pytest.mark.parametrize("path", [True, False], ids=["path", "no-path"])
@pytest.mark.parametrize("gateway", [True, False], ids=["gateway", "no-gateway"])
@pytest.mark.parametrize("checkout", [1, 0], ids=["checkout", "no-checkout"])
def test_pay_needs_the_portal_path_the_gateway_and_the_checkout_and_the_mail_agrees_with_the_page(
	site, path, gateway, checkout
):
	if not path:
		no_portal_path(site)
	if not gateway:
		no_default(site)
	site.webshop["enable_checkout"] = checkout
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc
	wanted = bool(path and gateway and checkout)

	context, html = drawn(site)
	link = payment.order_link("SAL-ORD-1")

	assert payment.configured("Z") is wanted
	assert bool(context.pay_form) is wanted and ("pay-for-order" in html) is wanted
	assert bool(link) is wanted  # the mail has a link exactly when the page has a form
	assert site.frappe.logged == []


def test_without_the_portal_path_the_page_is_plain_and_the_mail_has_no_pay_row(site, monkeypatch):
	no_portal_path(site)  # ERPNext 15.125: its get_payment_details needs the right on Payment Request
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc
	context, html = drawn(site)

	assert not context.pay_form and "pay-for-order" not in html and "WEBSHOP ORDER" in html
	assert pay_rows(summary_of(site, monkeypatch, "confirmation")) == []


def test_the_page_and_the_mail_stop_at_the_same_order_when_the_site_is_configured(site, monkeypatch):
	for doc in (
		order(),
		order(per_billed=100),
		order(status="Closed"),
		order(advance_paid=1200),
		order(docstatus=0),
	):
		site.doc = doc
		site.frappe.docs[("Sales Order", "SAL-ORD-1")] = doc
		assert bool(context_of(site).pay_form) is bool(payment.order_link("SAL-ORD-1")), doc


def test_a_page_that_ERPNext_denies_the_session_has_no_form_but_the_mail_still_has_the_link(site):
	"""The known limit: the mail is made in the session of the staff and cannot ask whether the recipient may see the
	order (`get_payment_details` of ERPNext asks the website permission of the session)."""

	def page_of_anyone(context):  # a page that renders although the session may not see the order
		context.doc, context.enabled_checkout = site.doc, 1

	site.fakes.webshop.get_context = page_of_anyone
	site.permitted = False
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc
	context, html = drawn(site)

	assert not context.pay_form and "pay-for-order" not in html and "WEBSHOP ORDER" in html
	assert payment.order_link("SAL-ORD-1")


# --- the payer of the gateway ----------------------------------------------------------------------------------


def request(portal):
	return SimpleNamespace(flags=SimpleNamespace(portal_payment=portal), email_to="staff@example.com")


def test_the_customer_who_pays_on_the_portal_is_the_payer_not_the_staff_user(site):
	pr = request(portal=True)
	payment.payer_email(pr)

	assert pr.email_to == "customer@example.com"


def test_a_payment_request_of_the_staff_keeps_its_address(site):
	pr = request(portal=False)
	payment.payer_email(pr)

	assert pr.email_to == "staff@example.com"
	assert hooks.doc_events["Payment Request"] == {"before_insert": "foss_booking.payment.payer_email"}


# --- the link of the approval mail -----------------------------------------------------------------------------


def test_the_approval_mail_names_the_order_only_when_payment_is_configured(site):
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc

	assert payment.order_link("SAL-ORD-1") == "https://shop.example/orders/SAL-ORD-1"
	assert payment.order_link("") == "" and payment.order_link(None) == ""
	site.webshop["enable_checkout"] = 0
	assert payment.order_link("SAL-ORD-1") == ""


def test_the_link_is_left_out_of_a_billed_or_closed_order(site):
	for doc in (order(per_billed=100), order(status="Closed")):
		site.frappe.docs[("Sales Order", "SAL-ORD-1")] = doc
		assert payment.order_link("SAL-ORD-1") == ""


@pytest.mark.parametrize(
	("label", "doc"),
	[
		("a draft", order(docstatus=0)),
		("a cancelled order", order(docstatus=2)),
		("an order paid in full in advance (nothing to pay)", order(advance_paid=1200)),
		("an On Hold order", order(status="On Hold")),
	],
	ids=lambda value: value if isinstance(value, str) else "",
)
def test_the_link_is_left_out_of_an_order_that_cannot_be_paid(site, label, doc):
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = doc

	assert payment.order_link("SAL-ORD-1") == "" and site.frappe.logged == []


@pytest.mark.parametrize("winner", ["webshop", "fossdoc_shop"])
def test_the_link_is_left_out_when_the_order_page_of_another_app_wins_the_route(site, winner):
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc
	site.page_winner = winner  # Webshop installed after this app: its page has a dead GET Pay

	assert payment.order_link("SAL-ORD-1") == "" and site.frappe.logged == []


def test_the_route_is_looked_up_once_per_request_and_not_when_payment_is_not_configured(site):
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc
	site.webshop["enable_checkout"] = 0
	payment.order_link("SAL-ORD-1")

	assert site.page_lookups == 0
	site.webshop["enable_checkout"] = 1
	payment.order_link("SAL-ORD-1")
	payment.order_link("SAL-ORD-1")

	assert site.page_lookups == 1


def test_a_failure_of_the_link_never_costs_the_mail(site):
	assert payment.order_link("NO-SUCH-ORDER") == ""
	assert [entry["title"] for entry in site.frappe.logged] == [
		"Booking: the payment link of the mail failed"
	]


@pytest.mark.parametrize("language", ["uk", "ru", "en"])
def test_the_summary_of_the_mail_has_the_pay_row_only_with_the_link(language):
	link = "https://shop.example/orders/SAL-ORD-1"
	with_link = wording.summary_rows(language, pay_link=link, **rows_args())
	without = wording.summary_rows(language, **rows_args())
	label = wording.words(language)["label"]

	assert with_link[:-1] == without
	assert with_link[-1] == (label["pay_link"], link, link)  # the words as the label, the address as the link
	assert (
		label["pay_link"] == {"uk": "Сплатити онлайн", "ru": "Оплатить онлайн", "en": "Pay online"}[language]
	)


@pytest.mark.parametrize("language", ["uk", "ru", "en"])
def test_the_text_part_of_the_approval_mail_has_the_address_to_pay(language):
	"""Frappe's text part keeps the words of a link, not its address (`Mail.text` does the same): a client that shows
	the text part alone must still find the address."""
	link = "https://shop.example/orders/SAL-ORD-1"
	paying = Mail(*sample_mail("confirmation", language, rental=True, pay_link=link))
	label = wording.words(language)["label"]["pay_link"]

	assert f"{label} {link}" in " ".join(paying.text.split())
	assert paying.rows[label] == link
	assert link not in Mail(*sample_mail("confirmation", language, rental=True)).text


def rows_args():
	return {
		"service": "Crane",
		"resources": (),
		"start": wording_time(),
		"end": wording_time(),
		"booker_zone": "Europe/Kyiv",
		"business_zone": "Europe/Kyiv",
		"rental": True,
	}


def summary_of(site, monkeypatch, kind, sales_order="SAL-ORD-1"):
	"""`send._summary` of a booking of a rental (the Booking Offer is faked)."""
	from foss_booking.notify import send

	offer = Dict(booking_mode="Rental", location_type="", title="Crane", translations=[])
	monkeypatch.setattr(site.frappe, "get_cached_doc", lambda doctype, name: offer, raising=False)
	doc = Dict(
		offer="Crane",
		location_snapshot="",
		start_utc=wording_time(),
		end_utc=wording_time(),
		duration_minutes=60,
		public_id="abcd1234efgh",
		sales_order=sales_order,
		owner_pending_since=None,
		hold_expires_at=None,
	)
	return send._summary(doc, kind, "en", ("Crane 1",), ("Europe/Kyiv", "Europe/Kyiv"))


def pay_rows(rows):
	return [row for row in rows if row[2]]


def test_only_the_confirmation_mail_carries_the_pay_row(site, monkeypatch):
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc
	link = "https://shop.example/orders/SAL-ORD-1"

	assert pay_rows(summary_of(site, monkeypatch, "confirmation")) == [("Pay online", link, link)]
	for kind in ("reminder", "cancelled", "rescheduled", "owner_new", "owner_cancelled", "owner_update"):
		assert pay_rows(summary_of(site, monkeypatch, kind)) == [], kind


def test_the_confirmation_has_no_pay_row_when_payment_is_not_configured_or_there_is_no_order(
	site, monkeypatch
):
	site.frappe.docs[("Sales Order", "SAL-ORD-1")] = site.doc
	site.webshop["enable_checkout"] = 0

	assert pay_rows(summary_of(site, monkeypatch, "confirmation")) == []
	site.webshop["enable_checkout"] = 1
	assert pay_rows(summary_of(site, monkeypatch, "confirmation", sales_order=None)) == []
	assert pay_rows(summary_of(site, monkeypatch, "confirmation", sales_order="")) == []


def test_the_pay_row_names_no_amount():
	link = "https://shop.example/orders/SAL-ORD-1"
	row = wording.summary_rows("en", pay_link=link, **rows_args())[-1]

	assert row == ("Pay online", link, link)
	assert not any(
		char.isdigit() for char in row[0]
	)  # the mail's total is without VAT, the page's sum with it


def wording_time():
	from datetime import datetime, timezone

	return datetime(2027, 3, 1, 12, 0, tzinfo=timezone.utc)


# --- the page route and the words ------------------------------------------------------------------------------


def run_check(
	monkeypatch,
	frappe,
	root,
	*,
	apps,
	cart_winner="foss_booking",
	page_winner="foss_booking",
	own_pages=(),
):
	"""`install.check_cart_templates` with the template loader and the page lookup faked (`own_pages`: the apps that ship
	a page `order`, as files under `root`); the Error Log rows."""
	from foss_booking import install

	class Env:
		def get_template(self, name):
			return SimpleNamespace(filename=f"/bench/apps/{cart_winner}/{cart_winner}/{name}")

	class TemplatePage:
		def __init__(self, path):
			assert path == "order"
			self.app = page_winner

	jinja = types.ModuleType("frappe.utils.jinja")
	jinja.get_jenv = lambda: Env()
	page = types.ModuleType("frappe.website.page_renderers.template_page")
	page.TemplatePage = TemplatePage
	for module in (jinja, page):
		monkeypatch.setitem(sys.modules, module.__name__, module)
	for app in own_pages:
		(root / app / "templates" / "pages").mkdir(parents=True)
		(root / app / "templates" / "pages" / "order.html").write_text("x")
	logged = []
	monkeypatch.setattr(frappe, "get_installed_apps", lambda: apps)
	monkeypatch.setattr(
		frappe, "get_app_path", lambda app, *parts: str(root.joinpath(app, *parts)), raising=False
	)
	monkeypatch.setattr(frappe, "log_error", lambda **kwargs: logged.append(kwargs), raising=False)
	install.check_cart_templates()
	return logged


def test_the_check_is_quiet_when_our_templates_and_our_order_page_win(frappe, monkeypatch, tmp_path):
	ours = ["frappe", "erpnext", "webshop", "foss_booking"]

	assert run_check(monkeypatch, frappe, tmp_path, apps=ours) == []
	assert (
		run_check(monkeypatch, frappe, tmp_path, apps=["frappe", "erpnext", "foss_booking"], page_winner="x")
		== []
	)


def test_the_check_names_the_app_whose_order_page_wins_and_says_to_install_after_webshop(
	frappe, monkeypatch, tmp_path
):
	for winner in ("webshop", "fossdoc_shop"):
		logged = run_check(
			monkeypatch, frappe, tmp_path, apps=["erpnext", "foss_booking", "webshop"], page_winner=winner
		)

		assert [entry["title"] for entry in logged] == [
			"Booking: the order page of another app wins over the payment page"
		]
		message = logged[0]["message"]
		assert f"resolves to the app {winner}" in message and "install foss_booking after webshop" in message
		assert "template_apps" not in message  # the route of a page does not follow it


def test_the_check_still_names_the_cart_templates_and_the_order_page_apart(frappe, monkeypatch, tmp_path):
	logged = run_check(
		monkeypatch,
		frappe,
		tmp_path,
		apps=["erpnext", "foss_booking", "webshop"],
		cart_winner="webshop",
		page_winner="webshop",
	)

	assert [entry["title"] for entry in logged] == [
		"Booking: Webshop cart templates win over the rental cart",
		"Booking: the order page of another app wins over the payment page",
	]
	assert "install foss_booking after webshop" in logged[0]["message"]
	assert (
		"template_apps" not in logged[0]["message"]
	)  # it brings the cart, not the order page: see AGENTS.md


def test_the_check_warns_when_our_page_replaces_the_order_page_of_another_app(frappe, monkeypatch, tmp_path):
	logged = run_check(
		monkeypatch,
		frappe,
		tmp_path,
		apps=["frappe", "erpnext", "webshop", "fossdoc_shop", "foss_booking"],
		own_pages=["fossdoc_shop"],
	)

	assert [entry["title"] for entry in logged] == [
		"Booking: the order page of another app is replaced by the payment page"
	]
	assert "fossdoc_shop" in logged[0]["message"]
	# ERPNext's and Webshop's own pages are the ones this app is made to replace: no warning
	assert (
		run_check(
			monkeypatch,
			frappe,
			tmp_path,
			apps=["erpnext", "webshop", "foss_booking"],
			own_pages=["erpnext", "webshop"],
		)
		== []
	)


# --- the files --------------------------------------------------------------------------------------------------


def test_the_page_is_made_of_the_template_the_controller_and_two_empty_package_files():
	pages = PACKAGE / "templates" / "pages"

	assert (PACKAGE / "templates" / "__init__.py").read_text() == (pages / "__init__.py").read_text() == ""
	source = (pages / "order.html").read_text(encoding="utf-8")
	assert '{% extends order_base_template or "webshop/templates/pages/order.html" %}' in source
	assert "{{ super() }}" in source
	assert "{% if pay_form -%}" in source and "href" not in source  # a form, never a link
	assert (pages / "order.py").is_file()


def test_pay_has_its_translations_in_uk_and_ru():
	import csv

	# ERPNext's own word: the context "Amount"; ERPNext translates it into Ukrainian itself, so `uk.csv` has no row
	for language, rows in (("uk", []), ("ru", [["Pay", "Оплатить", "Amount"]])):
		with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
			assert [row for row in csv.reader(handle) if row[0] == "Pay"] == rows
	assert '_("Pay", None, "Amount")' in (PACKAGE / "templates" / "pages" / "order.html").read_text(
		encoding="utf-8"
	)
