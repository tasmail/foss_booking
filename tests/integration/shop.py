"""PR6: the rental through the Webshop cart, sent as a request (`foss_booking/shop.py`), on a site with Webshop.

ka the product page: the period picker in place of "Add to Cart" (the page contract of `qa_verify`), not on a plain product;
kb the quote of a period (guest), a refused period, a product that is not rented;
kc add to cart: the line with its period, the hours as quantity, the hold; the cart page; a guest is refused;
kd a second period replaces the line (K13); the grid "Add to Cart" of a rental Item is refused; qty and notes changes;
ke the request: a mixed cart (K10) is ONE submitted Quotation also with "save as draft", valid for the decision time,
	the holds wait for the owner, the customer and the owner are mailed; no deadline when the time is 0 (K16);
kf the owner approves (Sales Order submit confirms, the customer is mailed); a request that expired is told and cannot
	be approved;
kg the owner declines (Set as Lost); the customer cancels a waiting request from the manage link of the mail;
kh an emptied cart is deleted and releases its hold; a removed line releases its hold;
ki the direct POST of Webshop's place_order is refused (403) with checkout off and on, no Sales Order, the cart intact;
	request_for_quotation over HTTP; a plain cart reaches Webshop's own methods; a taken period is HTTP 409;
kj two customers race for the same period: one wins, the other gets 409;
kk a hold that ran out in the cart: the cart says so; the request holds it again, or refuses when it is taken;
kl the cart page (GET /cart and Webshop's update_cart with_items) of a plain-only, a rental-only and a mixed cart;
km the price tiers (FB-5): day, week and month prices in the Item's UOM table, the quote, the cart line, the request, the
	Sales Order and the cards of the product page agree; a Pricing Rule on top of the tier price (cart and Desk); the hourly
	price edited in the Desk stays the price Webshop shows.
kn the online payment of an approved order (K3, variant B): with payment not configured the order page has no Pay and no
	error (checkout off, a gateway without its settings record, a gateway that is not the default one) and the approval
	mail has no order link; configured (the offline WayForPay test app as the gateway, `wayforpay_app`, a test-only
	dependency that is never bundled with this app), the customer's own Sales Order page has a Pay form whose POST is a
	302 to the gateway page with one Payment Request for the outstanding amount, the payer's address is the customer's,
	another customer, a Quotation and a POST without the CSRF token are refused, a repeated press cancels the unpaid request
	and makes a new one, and an unpaid Payment Request blocks cancelling the order until it is cancelled; a simulated payment
	books a Payment Entry (found through the automatic Sales Invoice) and that invoice (booked for nobody when the payer is
	a Guest or Webshop is disabled), the page then offers no Pay; a Sales Invoice is paid the same way. The press, the
	refusals and the payment need ERPNext 15.126 or later (the portal payment path of `make_payment_request`, found by
	`payment.portal_payment_path`: a customer holds the role Customer and no right on Payment Request, nothing else is
	granted); on an older ERPNext the app offers no payment at all: even with everything else configured the page has no
	Pay and the mail no link (checked), and the rest of that half is reported as NOT RUN in the summary.
Everything is named `ZZ ...`, the settings are put back and the data removed at the end. Needs ERPNext and Webshop.
"""

import json
import multiprocessing
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import frappe
from common import connect, local_slot

R = N = SITE = SITES = None
ZONE = ZoneInfo("Europe/Kyiv")
CRANE, HALL, NUT = "ZZ-SHOP-CRANE", "ZZ-SHOP-HALL", "ZZ-SHOP-NUT"
ITEMS = (CRANE, HALL, NUT)
USERS = ("zz-shop-a@example.com", "zz-shop-b@example.com")
OWNER = "zz-shop-owner@example.com"
PRICES = "ZZ Shop Prices"
GATEWAY = "ZZ Shop Gateway"
WAYFORPAY_NAME = "ZZ-KN"  # the settings record of the offline gateway of `kn` (the app `wayforpay_app`)
WAYFORPAY = f"WayForPay-{WAYFORPAY_NAME}"  # its Payment Gateway
PASSWORDS = {}
BOOKING_SETTINGS = {
	"enabled": 1,
	"business_time_zone": "Europe/Kyiv",
	"hold_minutes_unpaid": 15,
	"owner_decision_hours": 48,
	"contact_email": OWNER,
	"rental_open_requests_per_product": 0,
	"max_mails_per_recipient_per_day": 0,
}
SHOP_SETTINGS = (
	"enabled",
	"company",
	"price_list",
	"default_customer_group",
	"show_price",
	"show_price_in_quotation",
	"hide_price_for_guest",
	"enable_checkout",
	"save_quotations_as_draft",
	"payment_gateway_account",
	"payment_success_url",
)
SAVED = {}
DEFAULTS_KEY = "foss_booking_kn_default_gateway_accounts"  # the default gateway accounts `kn` switched off


def bind(report, names, site, sites_path):
	global R, N, SITE, SITES
	R, N, SITE, SITES = report, names, site, sites_path


# --- fixtures ----------------------------------------------------------------------------------------------------


def _single(doctype, values):
	for key, value in values.items():
		frappe.db.set_single_value(doctype, key, value)
	frappe.db.commit()
	frappe.clear_cache(doctype=doctype)


def shop(**values):
	_single("Webshop Settings", values)


def booking_settings(**values):
	_single("Booking Settings", values)


def _user(email, title):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": title,
				"user_type": "Website User",
				"send_welcome_email": 0,
				"roles": [{"role": "Customer"}],
			}
		).insert(ignore_permissions=True)
	PASSWORDS[email] = secrets.token_urlsafe(18)  # throw-away, only in this process
	from frappe.utils.password import update_password

	update_password(email, PASSWORDS[email])


def fixtures():
	"""The settings of the test (the old values are kept and put back), a price list, a crane (two units, round robin)
	and a hall (one unit) rented by the hour, a plain product, their Website Items and two shop customers."""
	from webshop.webshop.doctype.website_item.website_item import make_website_item

	frappe.set_user("Administrator")
	settings = frappe.get_doc("Booking Settings")
	SAVED["booking"] = {key: settings.get(key) for key in BOOKING_SETTINGS}
	cart = frappe.get_doc("Webshop Settings")
	SAVED["shop"] = {key: cart.get(key) for key in SHOP_SETTINGS}
	company = frappe.defaults.get_global_default("company")
	currency = frappe.db.get_value("Company", company, "default_currency")
	if not frappe.db.exists("Price List", PRICES):
		frappe.get_doc(
			{
				"doctype": "Price List",
				"price_list_name": PRICES,
				"currency": currency,
				"selling": 1,
				"enabled": 1,
			}
		).insert(ignore_permissions=True)
	booking_settings(**BOOKING_SETTINGS)
	shop(
		enabled=1,
		company=company,
		price_list=PRICES,
		default_customer_group=frappe.get_all(
			"Customer Group", filters={"is_group": 0}, pluck="name", limit=1
		)[0],
		show_price=1,
		show_price_in_quotation=1,
		hide_price_for_guest=0,
		enable_checkout=0,
		save_quotations_as_draft=0,
		payment_gateway_account="",
	)
	for code, rate, uom in ((CRANE, 100, "Hour"), (HALL, 50, "Hour"), (NUT, 7, "Nos")):
		if not frappe.db.exists("Item", code):
			item = frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_name": code.replace("-", " ").title(),
					"item_group": "Services",
					"stock_uom": uom,
					"is_stock_item": 0,
					"description": f"<div>{code} for the shop test</div>",
				}
			).insert(ignore_permissions=True)
			frappe.get_doc(
				{"doctype": "Item Price", "item_code": code, "price_list": PRICES, "price_list_rate": rate}
			).insert(ignore_permissions=True)
			web = make_website_item(item, save=False)
			web.update({"published": 1, "web_item_name": item.item_name, "website_warehouse": None})
			web.insert(ignore_permissions=True)
	units = {}
	for title in ("ZZ Shop Crane 1", "ZZ Shop Crane 2", "ZZ Shop Hall"):
		units[title] = frappe.db.get_value("Booking Resource", {"title": title}) or (
			frappe.get_doc({"doctype": "Booking Resource", "title": title, "kind": "Resource", "capacity": 1})
			.insert(ignore_permissions=True)
			.name
		)
	offers = {}
	for title, item, people, mode in (
		("ZZ Shop Crane", CRANE, ["ZZ Shop Crane 1", "ZZ Shop Crane 2"], "Round robin"),
		("ZZ Shop Hall", HALL, ["ZZ Shop Hall"], "Customer chooses"),
	):
		offers[item] = frappe.db.get_value("Booking Offer", {"title": title}) or (
			frappe.get_doc(
				{
					"doctype": "Booking Offer",
					"title": title,
					"is_published": 1,
					"booking_mode": "Rental",
					"assignment": mode,
					"slot_step_minutes": 60,
					"rental_min_hours": 2,
					"min_notice_minutes": 0,
					"horizon_days": 700,
					"item": item,
					"resources": [{"resource": units[p]} for p in people],
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
	for email, title in zip(USERS, ("ZZ Shop A", "ZZ Shop B"), strict=True):
		_user(email, title)
	frappe.db.commit()
	frappe.cache().delete_value("foss_booking:item_offers")
	from frappe.website.utils import clear_website_cache

	clear_website_cache()
	return units, offers


def _gateway():
	"""A test Payment Gateway Account (Webshop checkout needs one, or every login breaks)."""
	if not frappe.db.exists("Payment Gateway", GATEWAY):
		frappe.get_doc({"doctype": "Payment Gateway", "gateway": GATEWAY}).insert(ignore_permissions=True)
	name = frappe.db.get_value("Payment Gateway Account", {"payment_gateway": GATEWAY})
	if not name:
		company = frappe.defaults.get_global_default("company")
		account = frappe.get_all(
			"Account",
			filters={"company": company, "account_type": "Cash", "is_group": 0},
			pluck="name",
			limit=1,
		)[0]
		name = (
			frappe.get_doc(
				{
					"doctype": "Payment Gateway Account",
					"payment_gateway": GATEWAY,
					"payment_account": account,
					"currency": frappe.db.get_value("Account", account, "account_currency"),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
	frappe.db.commit()
	return name


def _cancel_all(documents):
	"""Cancel the submitted `(doctype, name)` documents in an order that the links allow: a document that is still
	linked to another is tried again after the others (a Payment Entry may have to go before its invoice, or after)."""
	pending = list(documents)
	for _round in range(4):
		left = []
		for doctype, name in pending:
			doc = frappe.get_doc(doctype, name)
			if doc.docstatus != 1:
				continue
			try:
				doc.cancel()
				frappe.db.commit()
			except frappe.ValidationError:
				frappe.db.rollback()
				left.append((doctype, name))
		pending = left
		if not pending:
			return


def _payment_documents(orders):
	"""Cancel and delete what the payment of the test orders made: the Payment Entries, the Sales Invoices, the Payment
	Requests with their Integration Requests (and the ledger rows of the cancelled vouchers, which only they made)."""
	orders = list(orders) or [""]
	requests = frappe.get_all("Payment Request", filters={"reference_name": ["in", orders]}, pluck="name")
	invoices = sorted(
		set(frappe.get_all("Sales Invoice Item", filters={"sales_order": ["in", orders]}, pluck="parent"))
	)
	entries = set(
		frappe.get_all(
			"Payment Entry Reference", filters={"reference_name": ["in", orders + invoices]}, pluck="parent"
		)
	) | set(frappe.get_all("Payment Entry", filters={"reference_no": ["in", requests or [""]]}, pluck="name"))
	documents = (
		[("Payment Entry", name) for name in sorted(entries)]
		+ [("Sales Invoice", name) for name in invoices]
		+ [("Payment Request", name) for name in requests]
	)
	_cancel_all(documents)
	vouchers = [name for _doctype, name in documents]
	for table in ("GL Entry", "Payment Ledger Entry"):
		if vouchers:
			frappe.db.sql(f"delete from `tab{table}` where voucher_no in %s", (tuple(vouchers),))
	for doctype, name in documents:
		if frappe.db.exists(doctype, name):
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	for name in frappe.get_all(
		"Integration Request",
		filters={"reference_doctype": "Payment Request", "reference_docname": ["in", requests or [""]]},
		pluck="name",
	):
		frappe.delete_doc("Integration Request", name, force=True, ignore_permissions=True)
	frappe.db.commit()


def _wayforpay_teardown():
	"""The offline gateway of `kn`: its Payment Gateway Account, Payment Gateway, settings record and bank account."""
	for name in frappe.get_all(
		"Payment Gateway Account", filters={"payment_gateway": WAYFORPAY}, pluck="name"
	):
		frappe.delete_doc("Payment Gateway Account", name, force=True, ignore_permissions=True)
	if frappe.db.exists("Payment Gateway", WAYFORPAY):
		frappe.delete_doc("Payment Gateway", WAYFORPAY, force=True, ignore_permissions=True)
	if frappe.db.exists("DocType", "WayForPay Settings") and frappe.db.exists(
		"WayForPay Settings", WAYFORPAY_NAME
	):
		frappe.delete_doc("WayForPay Settings", WAYFORPAY_NAME, force=True, ignore_permissions=True)
	for name in frappe.get_all("Account", filters={"account_name": WAYFORPAY}, pluck="name"):
		frappe.db.sql("delete from `tabGL Entry` where account = %s", (name,))
		frappe.delete_doc("Account", name, force=True, ignore_permissions=True)


def teardown():
	from foss_booking.booking_core import cells

	frappe.db.rollback()
	frappe.set_user("Administrator")
	customers = set(frappe.get_all("Portal User", filters={"user": ["in", USERS]}, pluck="parent"))
	quotations = set(frappe.get_all("Quotation Item", filters={"item_code": ["in", ITEMS]}, pluck="parent"))
	quotations |= set(
		frappe.get_all("Quotation", filters={"party_name": ["in", list(customers) or [""]]}, pluck="name")
	)
	orders = set(frappe.get_all("Sales Order Item", filters={"item_code": ["in", ITEMS]}, pluck="parent"))
	_payment_documents(orders)
	for doctype, names in (("Sales Order", orders), ("Quotation", quotations)):
		for name in sorted(names, reverse=True):
			doc = frappe.get_doc(doctype, name)
			if doc.docstatus == 1:
				doc.cancel()
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	offers = frappe.get_all("Booking Offer", filters={"title": ["like", "ZZ Shop%"]}, pluck="name")
	bookings = frappe.get_all("Booking", filters={"offer": ["in", offers or [""]]}, pluck="name")
	for name in bookings:
		cells.delete_cells([name])
		frappe.delete_doc("Booking", name, force=True, ignore_permissions=True, delete_permanently=True)
	for queue in frappe.get_all(
		"Email Queue",
		filters={"reference_doctype": "Booking", "reference_name": ["in", bookings or [""]]},
		pluck="name",
	):
		frappe.delete_doc("Email Queue", queue, force=True, ignore_permissions=True)
	for name in offers:
		frappe.delete_doc("Booking Offer", name, force=True, ignore_permissions=True)
	for name in frappe.get_all("Booking Resource", filters={"title": ["like", "ZZ Shop%"]}, pluck="name"):
		frappe.delete_doc("Booking Resource", name, force=True, ignore_permissions=True)
	for code in ITEMS:
		for doctype in ("Website Item", "Item Price"):
			for row in frappe.get_all(doctype, filters={"item_code": code}, pluck="name"):
				frappe.delete_doc(doctype, row, force=True, ignore_permissions=True)
		if frappe.db.exists("Item", code):
			frappe.delete_doc("Item", code, force=True, ignore_permissions=True)
	for customer in customers:
		for link in frappe.get_all(
			"Dynamic Link",
			filters={"link_doctype": "Customer", "link_name": customer},
			fields=["parenttype", "parent"],
		):
			if link.parenttype in ("Contact", "Address") and frappe.db.exists(link.parenttype, link.parent):
				frappe.delete_doc(link.parenttype, link.parent, force=True, ignore_permissions=True)
		frappe.delete_doc("Customer", customer, force=True, ignore_permissions=True)
	for email in USERS:
		for contact in frappe.get_all("Contact", filters={"email_id": email}, pluck="name"):
			frappe.delete_doc("Contact", contact, force=True, ignore_permissions=True)
		if frappe.db.exists("User", email):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	if "shop" in SAVED:
		shop(**SAVED.pop("shop"))
	if "booking" in SAVED:
		booking_settings(**SAVED.pop("booking"))
	for name in frappe.get_all("Payment Gateway Account", filters={"payment_gateway": GATEWAY}, pluck="name"):
		frappe.delete_doc("Payment Gateway Account", name, force=True, ignore_permissions=True)
	if frappe.db.exists("Payment Gateway", GATEWAY):
		frappe.delete_doc("Payment Gateway", GATEWAY, force=True, ignore_permissions=True)
	_wayforpay_teardown()
	for name in _saved_defaults():  # the default Payment Gateway Accounts of the site, put back
		if frappe.db.exists("Payment Gateway Account", name):
			frappe.db.set_value("Payment Gateway Account", name, "is_default", 1)
	frappe.defaults.clear_default(DEFAULTS_KEY)
	if frappe.db.exists("Price List", PRICES):
		frappe.delete_doc("Price List", PRICES, force=True, ignore_permissions=True)
	frappe.db.commit()
	frappe.cache().delete_value("foss_booking:item_offers")
	frappe.clear_cache()


def guarded(function):
	def run():
		if not {"erpnext", "webshop"} <= set(frappe.get_installed_apps()):
			R.check(f"{function.__name__}: needs ERPNext and Webshop", True, "skipped")
			return
		teardown()
		try:
			function()
		finally:
			teardown()

	run.__name__ = function.__name__
	return run


# --- helpers -----------------------------------------------------------------------------------------------------


def period(start, end):
	"""The four picker fields of `[start, end)` (aware instants), in the business zone."""
	s, e = start.astimezone(ZONE), end.astimezone(ZONE)
	return {
		"start_date": s.date().isoformat(),
		"start_time": f"{s:%H:%M}",
		"end_date": e.date().isoformat(),
		"end_time": f"{e:%H:%M}",
	}


def as_user(user, function, *args, **kwargs):
	"""Call as the shop customer `user` (English answers), then back to the Administrator."""
	frappe.set_user(user)
	frappe.local.lang = "en"
	try:
		return function(*args, **kwargs)
	finally:
		frappe.set_user("Administrator")


def add(user, item, start, end):
	from foss_booking import shop as app

	result = as_user(user, app.add_to_cart, item, **period(start, end))
	frappe.db.commit()
	return result


def refusal(call):
	try:
		call()
	except Exception as error:  # noqa: BLE001 - the kind is what is checked
		frappe.db.rollback()
		frappe.clear_messages()
		return type(error).__name__, getattr(error, "http_status_code", 0), str(error)
	return None


def cart_of(user):
	rows = frappe.get_all(
		"Quotation",
		filters={"contact_email": user, "order_type": "Shopping Cart", "docstatus": 0},
		pluck="name",
	)
	return frappe.get_doc("Quotation", rows[0]) if rows else None


def booking(name):
	return frappe.db.get_value("Booking", name, ["*"], as_dict=True) if name else None


def cells(name):
	return frappe.db.count("Booking Slot Cell", {"booking": name})


def line(doc, item):
	return next((row for row in doc.items if row.item_code == item), None)


def mails(address, bookings):
	"""The subjects of the Email Queue rows to `address` about these Bookings."""
	import email
	from email import policy

	rows = frappe.db.sql(
		"""select q.message from `tabEmail Queue` q join `tabEmail Queue Recipient` r on r.parent = q.name
		where r.recipient = %s and q.reference_doctype = 'Booking' and q.reference_name in %s order by q.creation""",
		(address, tuple(bookings) or ("",)),
	)
	return [str(email.message_from_string(message, policy=policy.SMTP)["Subject"]) for (message,) in rows]


def mail_text(address, booking_name, part="plain", first=False):
	"""The `part` ("plain" or "html") of the latest mail to `address` about the Booking (the first one with `first`)."""
	import email
	from email import policy

	rows = frappe.db.sql(
		f"""select q.message from `tabEmail Queue` q join `tabEmail Queue Recipient` r on r.parent = q.name
		where r.recipient = %s and q.reference_name = %s order by q.creation {"asc" if first else "desc"} limit 1""",
		(address, booking_name),
	)
	if not rows:
		return ""
	msg = email.message_from_string(rows[0][0], policy=policy.SMTP)
	return msg.get_body((part,)).get_content()


def has_money(text, amount, currency):
	"""Whether `text` (a page or a plain mail) holds `amount` as the shop writes money; white space is not compared."""
	from html import unescape

	want = " ".join(frappe.utils.fmt_money(amount, currency=currency).split())
	return want in " ".join(unescape(text).split())


def send_request(user):
	"""The cart page's "Send rental request": Webshop's `request_for_quotation`, answered by the guard."""
	from foss_booking import shop as app

	name = as_user(user, app.request_for_quotation)
	frappe.db.commit()
	return frappe.get_doc("Quotation", name)


def now_db():
	return datetime.now(timezone.utc).replace(tzinfo=None)


# --- ka: the product page ----------------------------------------------------------------------------------------


def _inner(body, attribute):
	start = re.search(
		rf"<([a-z][a-z0-9-]*)\b[^>]*\s{re.escape(attribute)}(?=[\s=/>])[^>]*>", body, re.IGNORECASE
	)
	if not start:
		return None
	depth = 1
	for tag in re.finditer(rf"<(/?){start.group(1)}\b[^>]*>", body[start.end() :], re.IGNORECASE):
		depth += -1 if tag.group(1) else 1
		if depth == 0:
			return body[start.end() : start.end() + tag.start()]
	return None


MONEY = re.compile(r"[$€£₴₽]\s?\d|\d[\d\s.,  ]*\s?(?:[$€£₴₽]|\b(?:UAH|USD|EUR)\b)")


@guarded
def scenario_ka():
	import m4

	fixtures()
	m4.start_server()
	route = frappe.db.get_value("Website Item", {"item_code": CRANE}, "route")
	page = m4.http_call("GET", f"/{route}")
	body = page.text
	picker = _inner(body, "data-fb-rental-picker")
	quote = _inner(picker or "", "data-fb-quote")
	R.check(
		"ka the rental product page has the period picker with an empty quote and no price of its own",
		page.status == 200
		and picker is not None
		and quote == ""
		and not MONEY.search(re.sub(r"<[^>]+>", " ", picker.replace(quote, "", 1))),
		(page.status, picker is not None, quote),
	)
	R.check(
		"ka ... start and end with date and time, the button, no frame, no old widget, the shop's price once",
		all(f'name="{n}"' in picker for n in ("start_date", "start_time", "end_date", "end_time"))
		and "data-fb-add" in picker
		and "<iframe" not in body
		and "data-foss-rental" not in body
		and len(re.findall(r'\bclass="product-price"', body)) == 1
		and ".btn-add-to-cart{display:none" in body
		and "/assets/foss_booking/js/rental_picker.js" in body,
		len(re.findall(r'\bclass="product-price"', body)),
	)
	R.check(
		"ka the picker stands right under the shop's price, before the description",
		body.index('class="product-price"')
		< body.index("data-fb-rental-picker")
		< body.index(f"{CRANE} for the shop test", body.index("data-fb-rental-picker"))
		and body.index('class="product-description"') < body.index("data-fb-rental-picker"),
	)
	R.check(
		"ka the shop shows a price: one muted line says the prices are without VAT, under the price, before the picker",
		body.count("data-fb-vat-note") == 1
		and body.count("Prices are shown without VAT.") == 1
		and body.index('class="product-price"')
		< body.index("data-fb-vat-note")
		< body.index("data-fb-rental-picker"),
		body.count("data-fb-vat-note"),
	)
	R.check(
		"ka the picker brings the booking stylesheet (its fields are visible whatever the kit does)",
		'<link rel="stylesheet" href="/assets/foss_booking/css/booking.css">' in body
		and body.index("booking.css") < body.index("data-fb-rental-picker"),
	)
	# the shop prints `_(web_long_description)`: a Translation of the description must still reach the page. Frappe matches
	# the exact string (markup included), which is what the page translates
	web = frappe.db.get_value(
		"Website Item", {"item_code": CRANE}, ["web_long_description", "description"], as_dict=True
	)
	source = (
		web.web_long_description
		if frappe.utils.strip_html(web.web_long_description or "").strip()
		else web.description
	)
	was_enabled = frappe.db.get_value("Language", "uk", "enabled")
	frappe.db.set_value("Language", "uk", "enabled", 1)
	translation = frappe.get_doc(
		{
			"doctype": "Translation",
			"language": "uk",
			"source_text": source,
			"translated_text": "ZZ translated uk",
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()
	from frappe.website.utils import clear_website_cache

	clear_website_cache()
	try:
		uk = m4.http_call("GET", f"/{route}?_lang=uk", headers={"Accept-Language": "uk"})
		en = m4.http_call("GET", f"/{route}", headers={"Accept-Language": "en"})
		R.check(
			"ka the description follows the language: translated for uk, as written for en, the picker in front of both",
			"ZZ translated uk" in uk.text
			and uk.text.index("data-fb-rental-picker") < uk.text.index("ZZ translated uk")
			and source in en.text
			and "ZZ translated uk" not in en.text,
			(uk.status, "ZZ translated uk" in uk.text, source in en.text),
		)
		R.check(
			"ka the line about VAT follows the language of the page",
			"Ціни вказано без ПДВ." in uk.text and "Prices are shown without VAT." not in uk.text,
			re.findall(r"data-fb-vat-note>[^<]*", uk.text),
		)
		R.check(
			"ka the unit of the product (Hour) is translated on the page: Година for uk, Hour for en, in the price line",
			"/ Година)" in uk.text and "/ Hour)" not in uk.text and "/ Hour)" in en.text,
			(re.findall(r"/ [^)<]*\)", uk.text), re.findall(r"/ [^)<]*\)", en.text)),
		)
	finally:
		frappe.delete_doc("Translation", translation.name, force=True, ignore_permissions=True)
		frappe.db.set_value("Language", "uk", "enabled", was_enabled)
		frappe.db.commit()
		clear_website_cache()
	# the calendar the picker opens: Frappe sends the reply of the function as {"message": ...}, which the script unwraps
	month = local_slot(2, 9).astimezone(ZONE).strftime("%Y-%m")
	days = m4.http_call(
		"GET", f"/api/method/foss_booking.pages.api.rental_days?item_code={CRANE}&month={month}"
	)
	body = json.loads(days.text) if days.status == 200 else {}
	reply = body.get("message") or {}
	R.check(
		"ka the calendar endpoint answers a guest as {message: {ok, zone, starts}} with free starts",
		days.status == 200
		and reply.get("ok") is True
		and bool(reply.get("zone"))
		and bool(reply.get("starts")),
		(days.status, list(body), list(reply)),
	)
	plain = m4.http_call("GET", f"/{frappe.db.get_value('Website Item', {'item_code': NUT}, 'route')}")
	R.check(
		"ka a plain product keeps Webshop's own Add to Cart and gets no picker",
		plain.status == 200 and "data-fb-rental-picker" not in plain.text and "btn-add-to-cart" in plain.text,
	)
	shop(show_price=0)
	clear_website_cache()
	no_price = m4.http_call("GET", f"/{route}")
	R.check(
		"ka the shop shows no price: no line about VAT, the picker is there",
		no_price.status == 200
		and "data-fb-rental-picker" in no_price.text
		and "data-fb-vat-note" not in no_price.text
		and "without VAT" not in no_price.text
		and 'class="product-price"' not in no_price.text,
		(no_price.status, no_price.text.count("data-fb-vat-note")),
	)
	shop(show_price=1)
	booking_settings(enabled=0)
	clear_website_cache()
	off = m4.http_call("GET", f"/{route}")
	R.check(
		"ka while the booking is off the rental product has no picker",
		"data-fb-rental-picker" not in off.text,
	)
	booking_settings(enabled=1)
	clear_website_cache()


# --- kb: the quote -----------------------------------------------------------------------------------------------


@guarded
def scenario_kb():
	import m4

	from foss_booking import shop as app

	fixtures()
	m4.start_server()
	m4.reset_counters()
	start, end = local_slot(70, 9), local_slot(70, 12)
	answer = m4.http_call(
		"POST", "/api/method/foss_booking.shop.quote", form={"item_code": CRANE, **period(start, end)}
	)
	lines = answer.json().get("lines") if answer.status == 200 else None
	R.check(
		"kb a guest gets the quote: the time, the hours at the shop's price, the minimum, a free unit",
		answer.status == 200
		and lines
		and any("3 h" in text for text in lines)
		and any(re.search(r"3 h at .*100.* per hour = .*300", text) for text in lines)
		and any("minimum is 2 h" in text for text in lines)
		and answer.json().get("free") is True,
		lines,
	)
	short = refusal(lambda: as_user(USERS[0], app.quote, CRANE, **period(start, start + timedelta(hours=1))))
	R.check(
		"kb a period below the minimum of the Offer is refused with the rule's message",
		short and short[1] == 417 and "minimum of 2 h" in short[2],
		short,
	)
	bad = m4.http_call(
		"POST",
		"/api/method/foss_booking.shop.quote",
		form={"item_code": CRANE, **period(start, start), "end_time": "07:30"},
	)
	R.check(
		"kb a period that is not on the grid or ends before it starts is refused",
		bad.status == 417,
		bad.status,
	)
	plain = m4.http_call(
		"POST", "/api/method/foss_booking.shop.quote", form={"item_code": NUT, **period(start, end)}
	)
	R.check(
		"kb a product that is not rented gets no quote",
		plain.status == 417 and "cannot be rented" in plain.text,
	)
	get = m4.http_call("GET", "/api/method/foss_booking.shop.quote?item_code=" + CRANE)
	R.check("kb the quote answers POST only", get.status in (403, 405), get.status)
	for title, values in (
		("ZZ Shop 10 percent", {"discount_percentage": 10}),
		("ZZ Shop 20 percent margin", {"margin_type": "Percentage", "margin_rate_or_amount": 20}),
	):
		rule = frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": title,
				"apply_on": "Item Code",
				"items": [{"item_code": CRANE}],
				"selling": 1,
				"rate_or_discount": "Discount Percentage",
				"company": frappe.defaults.get_global_default("company"),
				**values,
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()
		try:
			quoted = as_user(USERS[0], app.quote, CRANE, **period(start, end))
			add(USERS[0], CRANE, start, end)  # a second add replaces the line, priced anew
			cart = cart_of(USERS[0])
			row = line(cart, CRANE)
			billed = next(text for text in quoted["lines"] if text.startswith("Billed"))
			R.check(
				f"kb with the Pricing Rule {title!r} the quote shows the price the cart line gets (one price)",
				row.rate != 100
				and frappe.utils.fmt_money(row.amount, currency=cart.currency) in billed
				and frappe.utils.fmt_money(row.rate, currency=cart.currency) in billed,
				(billed, row.rate, row.amount),
			)
		finally:
			frappe.delete_doc("Pricing Rule", rule.name, force=True, ignore_permissions=True)
			frappe.db.commit()
	# a price list in a currency other than the company's: the quote is the cart line (the list rate is not converted)
	company_currency = frappe.db.get_value(
		"Company", frappe.defaults.get_global_default("company"), "default_currency"
	)
	foreign = "USD" if company_currency == "EUR" else "EUR"
	was_enabled = frappe.db.get_value("Currency", foreign, "enabled")
	known = frappe.db.exists(
		"Currency Exchange",
		{"date": frappe.utils.nowdate(), "from_currency": foreign, "to_currency": company_currency},
	)
	exchange = (
		None
		if known
		else frappe.get_doc(
			{
				"doctype": "Currency Exchange",
				"date": frappe.utils.nowdate(),
				"from_currency": foreign,
				"to_currency": company_currency,
				"exchange_rate": 40,
				"for_selling": 1,
				"for_buying": 1,
			}
		).insert(ignore_permissions=True)
	)
	list_name = "ZZ Shop Foreign"
	frappe.db.set_value("Currency", foreign, "enabled", 1)
	frappe.get_doc(
		{
			"doctype": "Price List",
			"price_list_name": list_name,
			"currency": foreign,
			"selling": 1,
			"enabled": 1,
		}
	).insert(ignore_permissions=True)
	frappe.get_doc(
		{"doctype": "Item Price", "item_code": CRANE, "price_list": list_name, "price_list_rate": 12.5}
	).insert(ignore_permissions=True)
	shop(price_list=list_name)
	frappe.db.commit()
	try:
		quoted = as_user(USERS[0], app.quote, CRANE, **period(start, end))
		add(USERS[0], CRANE, start, end)
		cart = cart_of(USERS[0])
		row = line(cart, CRANE)
		billed = next(text for text in quoted["lines"] if text.startswith("Billed"))
		R.check(
			f"kb a {foreign} price list on a {company_currency} company: the quote shows the rate and the amount of the cart line",
			cart.currency == foreign
			and (row.rate, row.amount) == (12.5, 37.5)
			and frappe.utils.fmt_money(row.rate, currency=cart.currency) in billed
			and frappe.utils.fmt_money(row.amount, currency=cart.currency) in billed,
			(billed, cart.currency, row.rate, row.amount),
		)
	finally:
		shop(price_list=PRICES)
		for name in frappe.get_all("Item Price", filters={"price_list": list_name}, pluck="name"):
			frappe.delete_doc("Item Price", name, force=True, ignore_permissions=True)
		frappe.delete_doc("Price List", list_name, force=True, ignore_permissions=True)
		if exchange:
			frappe.delete_doc("Currency Exchange", exchange.name, force=True, ignore_permissions=True)
		frappe.db.set_value("Currency", foreign, "enabled", was_enabled)
		frappe.db.commit()


# --- kc: add to cart ---------------------------------------------------------------------------------------------


@guarded
def scenario_kc():
	import m4

	units, _offers = fixtures()
	start, end = (
		local_slot(71, 9),
		local_slot(72, 11, weekday=1),
	)  # Monday 09:00 to Tuesday a week later 11:00
	hours = int((end - start).total_seconds() // 3600)
	add(USERS[0], CRANE, start, end)
	cart = cart_of(USERS[0])
	row = line(cart, CRANE)
	held = booking(row.booking)
	expected_expiry = now_db() + timedelta(minutes=15)
	R.check(
		"kc the cart line carries the period, the hours as quantity, the unit and its Booking",
		row
		and row.qty == hours
		and row.amount == 100 * hours
		and row.is_bookable == 1
		and row.booking_resource in (units["ZZ Shop Crane 1"], units["ZZ Shop Crane 2"])
		and held
		and (held.start_utc, held.end_utc)
		== (
			start.astimezone(timezone.utc).replace(tzinfo=None),
			end.astimezone(timezone.utc).replace(tzinfo=None),
		),
		(row and row.qty, row and row.amount, held and held.start_utc),
	)
	R.check(
		"kc the period is held for the cart (hold_minutes_unpaid), linked both ways, with the customer's address",
		held.status == "Pending confirmation"
		and held.hold_expires_at
		and abs((held.hold_expires_at - expected_expiry).total_seconds()) < 120
		and not held.owner_pending_since
		and (held.quotation, held.quotation_item) == (cart.name, row.name)
		and held.booker_email == USERS[0]
		and held.customer == cart.party_name
		and cells(held.name) > 0,
		(held.status, held.hold_expires_at, held.quotation, held.booker_email),
	)
	R.check(
		"kc the line description starts with the period (the portal pages show it), times of the business zone",
		row.description.startswith("<p>Rental period: ")
		and f"{start.astimezone(ZONE):%H:%M}" in row.description.split("</p>")[0],
		row.description[:120],
	)
	from webshop.webshop.shopping_cart.cart import get_cart_quotation

	context = as_user(USERS[0], get_cart_quotation)
	items_html = frappe.render_template("templates/includes/cart/cart_items.html", context)
	order_html = frappe.render_template("templates/includes/cart/place_order.html", context)
	R.check(
		"kc the cart page shows the period on the rental line, no +/- buttons, the quantity kept hidden",
		"data-fb-period" in items_html
		and "Rental period:" in items_html
		and ".number-spinner{visibility:hidden}" in items_html
		and ".item-rate{white-space:nowrap}" in items_html
		and "cart-qty" in items_html
		and "remove-cart-item" in items_html,
		items_html[:300],
	)
	previous = frappe.local.lang
	frappe.local.lang = (
		"uk"  # the page language: the unit of the line is master data ("Hour"), shown translated
	)
	try:
		uk_items = frappe.render_template("templates/includes/cart/cart_items.html", context)
	finally:
		frappe.local.lang = previous
	R.check(
		"kc the quantity of the rental row names the unit in the language of the page (Hour: Година for uk, as is for en)",
		re.search(r"\(\S+ Година\)", uk_items) is not None
		and re.search(r"\(\S+ Hour\)", items_html) is not None
		and "Година" not in items_html,
		(
			re.findall(r"\([^()]*(?:Година|Hour)\)", uk_items),
			re.findall(r"\([^()]*(?:Година|Hour)\)", items_html),
		),
	)
	# Webshop draws its price cell when checkout is on or the price is shown in the quotation
	checkout = bool(frappe.db.get_single_value("Webshop Settings", "enable_checkout"))
	shop(show_price_in_quotation=0)
	try:
		hidden = frappe.render_template(
			"templates/includes/cart/cart_items.html", as_user(USERS[0], get_cart_quotation)
		)
	finally:
		shop(show_price_in_quotation=1)
	R.check(
		"kc the rental row says the amount of the line, without VAT, also when Webshop shows no price in the quotation",
		"data-fb-amount" in hidden
		and has_money(hidden, row.net_amount, cart.currency)
		and "without VAT" in hidden
		and ("item-subtotal" in hidden) == checkout,  # Webshop's own cell follows its settings, ours does not
		hidden[-400:],
	)
	R.check(
		'kc the cart button is "Send rental request" (Webshop\'s request button class)',
		"Send rental request" in order_html
		and "btn-request-for-quotation" in order_html
		and "btn-place-order" not in order_html,
	)
	m4.start_server()
	guest = m4.http_call(
		"POST", "/api/method/foss_booking.shop.add_to_cart", form={"item_code": CRANE, **period(start, end)}
	)
	R.check("kc a guest cannot put a rental into a cart (log in first)", guest.status == 403, guest.status)


# --- kd: K13, the grid, qty and notes ----------------------------------------------------------------------------


@guarded
def scenario_kd():
	from webshop.webshop.shopping_cart import cart as webshop_cart

	fixtures()
	first = (local_slot(73, 9), local_slot(73, 12))
	add(USERS[0], HALL, *first)
	old = line(cart_of(USERS[0]), HALL).booking
	second = (local_slot(73, 10), local_slot(73, 14))  # overlaps the first on the same (only) hall
	add(USERS[0], HALL, *second)
	cart = cart_of(USERS[0])
	rows = [row for row in cart.items if row.item_code == HALL]
	new = booking(rows[0].booking)
	R.check(
		"kd a second period of the same Item replaces the line and releases the old hold (K13)",
		len(rows) == 1
		and rows[0].booking != old
		and booking(old).status == "Cancelled"
		and cells(old) == 0
		and rows[0].qty == 4
		and new.status == "Pending confirmation",
		(len(rows), booking(old).status, rows[0].qty),
	)
	before = [(row.item_code, row.qty) for row in cart.items]
	grid = refusal(lambda: as_user(USERS[0], webshop_cart.update_cart, CRANE, 1))
	R.check(
		'kd the grid/list "Add to Cart" of a rental Item is refused: choose the period on the product page',
		grid and grid[1] == 417 and "choose the period on the product page" in grid[2],
		grid,
	)
	R.check(
		"kd ... the cart is unchanged",
		[(row.item_code, row.qty) for row in cart_of(USERS[0]).items] == before,
	)
	as_user(USERS[0], webshop_cart.update_cart, HALL, 1, additional_notes="Gate 3")
	frappe.db.commit()
	row = line(cart_of(USERS[0]), HALL)
	R.check(
		"kd a quantity sent by the cart page does not change the hours; the notes are kept with the hold",
		row.qty == 4
		and row.additional_notes == "Gate 3"
		and row.booking == new.name
		and new.status != "Cancelled",
		(row.qty, row.additional_notes),
	)


# --- ke: the request ---------------------------------------------------------------------------------------------


@guarded
def scenario_ke():
	from webshop.webshop.shopping_cart import cart as webshop_cart

	fixtures()
	shop(save_quotations_as_draft=1)  # the request is submitted anyway
	start, end = local_slot(74, 9), local_slot(74, 13)
	add(USERS[0], CRANE, start, end)
	as_user(USERS[0], webshop_cart.update_cart, NUT, 5)
	frappe.db.commit()
	add(USERS[0], HALL, start, end)
	before = cart_of(USERS[0])
	old_hashes = {row.booking: booking(row.booking).token_hash for row in before.items if row.booking}
	request = send_request(USERS[0])
	names = [row.booking for row in request.items if row.booking]
	held = [booking(name) for name in names]
	R.check(
		"ke a mixed cart (two rentals and a plain product) is ONE submitted Quotation, also with save-as-draft (K10)",
		request.name == before.name
		and request.docstatus == 1
		and request.status == "Open"
		and sorted(row.item_code for row in request.items) == sorted(ITEMS)
		and line(request, NUT).qty == 5,
		(request.docstatus, request.status, [row.item_code for row in request.items]),
	)
	R.check(
		"ke the request is valid for the owner's decision time in whole days (48 h: 2 days)",
		str(request.valid_till) == frappe.utils.add_days(frappe.utils.nowdate(), 2),
		request.valid_till,
	)
	deadline = now_db() + timedelta(hours=48)
	R.check(
		"ke the holds wait for the owner until the deadline, with a new token for the customer's manage link",
		len(held) == 2
		and all(
			b.status == "Pending confirmation"
			and b.owner_pending_since
			and abs((b.hold_expires_at - deadline).total_seconds()) < 120
			and b.token_hash != old_hashes[b.name]
			and cells(b.name) > 0
			for b in held
		),
		[(b.status, b.hold_expires_at) for b in held],
	)
	to_customer, to_owner = mails(USERS[0], names), mails(OWNER, names)
	R.check(
		'ke the customer gets "request received" for each rental line, the owner "new rental request"',
		len(to_customer) == 2
		and all("rental request is received" in subject for subject in to_customer)
		and len(to_owner) == 2,
		(to_customer, to_owner),
	)
	R.check("ke the cart is empty after the request (a new cart starts)", cart_of(USERS[0]) is None)
	R.check(
		"ke the owner's mail opens the Quotation (where the decision is made)",
		f"/app/quotation/{request.name}" in mail_text(OWNER, names[0]),
		mail_text(OWNER, names[0])[-300:],
	)

	# a Desk quotation of the same Items mails nobody
	from foss_booking import orders

	desk = frappe.get_doc(
		{
			"doctype": "Quotation",
			"quotation_to": "Customer",
			"party_name": request.party_name,
			"order_type": "Sales",
			"company": request.company,
			"items": [
				{
					"item_code": HALL,
					"qty": 1,
					"rental_start": local_slot(75, 9).astimezone(orders._system_zone()).replace(tzinfo=None),
					"rental_end": local_slot(75, 11).astimezone(orders._system_zone()).replace(tzinfo=None),
				}
			],
		}
	).insert()
	desk.submit()
	frappe.db.commit()
	desk_booking = desk.items[0].booking
	R.check(
		"ke a Desk quotation sends no request mail (only the Webshop cart does)",
		desk_booking and not mails(USERS[0], [desk_booking]) and not mails(OWNER, [desk_booking]),
	)

	# K16: no deadline
	booking_settings(owner_decision_hours=0)
	add(USERS[1], CRANE, local_slot(76, 9), local_slot(76, 11))
	waiting = send_request(USERS[1])
	b = booking(waiting.items[0].booking)
	R.check(
		"ke owner_decision_hours 0: no deadline, no validity date; the request waits for the owner (K16)",
		not waiting.valid_till
		and b.status == "Pending confirmation"
		and b.hold_expires_at is None
		and b.owner_pending_since,
		(waiting.valid_till, b.hold_expires_at),
	)
	from foss_booking.booking_core import jobs

	jobs.expire_holds(datetime.now(timezone.utc) + timedelta(days=30))
	R.check("ke ... the expiry job leaves it waiting", booking(b.name).status == "Pending confirmation")


# --- kf: approve, expiry -----------------------------------------------------------------------------------------


@guarded
def scenario_kf():
	from erpnext.selling.doctype.quotation.quotation import make_sales_order

	fixtures()
	add(USERS[0], CRANE, local_slot(77, 9), local_slot(77, 12))
	request = send_request(USERS[0])
	name = request.items[0].booking
	so = make_sales_order(request.name)
	so.delivery_date = so.delivery_date or frappe.utils.nowdate()
	so.insert()
	so.submit()
	frappe.db.commit()
	b = booking(name)
	R.check(
		"kf the owner approves with Create > Sales Order + Submit: the Booking is Confirmed and linked to the order",
		b.status == "Confirmed"
		and b.sales_order == so.name
		and b.sales_order_item == so.items[0].name
		and b.hold_expires_at is None
		and not b.owner_pending_since
		and so.items[0].booking == name
		and so.items[0].qty == 3,
		(b.status, b.sales_order, so.items[0].booking),
	)
	R.check(
		"kf the customer is mailed the confirmation",
		any("rental request is received" not in s for s in mails(USERS[0], [name]))
		and len(mails(USERS[0], [name])) == 2,
		mails(USERS[0], [name]),
	)

	from foss_booking.booking_core import service as core

	text = mail_text(USERS[0], name)
	R.check(
		"kf the request mail shows the amount of the Quotation line and the confirmation that of the Sales Order line, "
		"without VAT",
		has_money(mail_text(USERS[0], name, first=True), request.items[0].net_amount, request.currency)
		and has_money(text, so.items[0].net_amount, so.currency)
		and so.items[0].net_amount == request.items[0].net_amount
		and "without VAT" in text,
		(request.items[0].net_amount, so.items[0].net_amount, text[-400:]),
	)
	found = re.search(r"#id=([\w-]+)&t=([\w-]+)", text)
	R.check(
		"kf the confirmation mail carries a manage link with a token that opens the booking",
		bool(found) and core.find_by_token(found.group(1), found.group(2)) == name,
		text[-300:],
	)

	# after approval the manage link of the mail may not cancel or move the rental (it is the order's now)

	for label, call in (
		("cancel", lambda: core.cancel_booking(name, by="Booker")),
		("move", lambda: core.reschedule_booking(name, local_slot(77, 13).isoformat(), by="Booker")),
	):
		refused = refusal(call)
		R.check(
			f"kf after approval the customer may not {label} the rental online (contact the business)",
			refused
			and "contact the business" in refused[2]
			and booking(name).status == "Confirmed"
			and cells(name) > 0,
			refused,
		)

	# the owner did not decide in time
	from foss_booking.booking_core import jobs

	add(USERS[1], HALL, local_slot(78, 9), local_slot(78, 12))
	late = send_request(USERS[1])
	gone = late.items[0].booking
	jobs.expire_holds(datetime.now(timezone.utc) + timedelta(hours=49))
	frappe.db.commit()
	R.check(
		"kf after the deadline the request's hold expires, its cells are free and the customer is told",
		booking(gone).status == "Expired"
		and cells(gone) == 0
		and any("expired" in s for s in mails(USERS[1], [gone])),
		(booking(gone).status, mails(USERS[1], [gone])),
	)
	refused = refusal(lambda: make_sales_order(late.name).insert())
	R.check(
		"kf the expired request cannot be approved any more (the customer was told)",
		refused
		and "has expired" in refused[2]
		and not frappe.get_all("Sales Order Item", filters={"prevdoc_docname": late.name}),
		refused,
	)


# --- kg: decline, customer cancel --------------------------------------------------------------------------------


@guarded
def scenario_kg():
	fixtures()
	add(USERS[0], CRANE, local_slot(79, 9), local_slot(79, 12))
	request = send_request(USERS[0])
	name = request.items[0].booking
	request.reload()
	request.declare_enquiry_lost([{"lost_reason": "Declined"}], [], detailed_reason="Fully booked")
	frappe.db.commit()
	R.check(
		'kg "Set as Lost" declines: the hold is cancelled, the cells free, the customer told',
		frappe.db.get_value("Quotation", request.name, "status") == "Lost"
		and booking(name).status == "Cancelled"
		and cells(name) == 0
		and any("declined" in s for s in mails(USERS[0], [name])),
		(booking(name).status, mails(USERS[0], [name])),
	)
	R.check(
		"kg the declined mail shows the period, so also the amount of the Quotation line, without VAT",
		has_money(mail_text(USERS[0], name), request.items[0].net_amount, request.currency),
		mail_text(USERS[0], name)[-400:],
	)

	# the customer cancels from the manage link of the "request received" mail (a guest page, token checked)
	from foss_booking.pages import service

	add(USERS[1], CRANE, local_slot(80, 9), local_slot(80, 12))
	add(USERS[1], HALL, local_slot(80, 9), local_slot(80, 12))
	pending = send_request(USERS[1])
	first, other = (row.booking for row in pending.items if row.booking)
	from foss_booking.booking_core import service as core

	before = booking(first).start_utc
	moved = refusal(lambda: core.reschedule_booking(first, local_slot(80, 13).isoformat(), by="Booker"))
	R.check(
		"kg the customer may not move a waiting request's period from the manage link (the request keeps it)",
		moved and "contact the business" in moved[2] and booking(first).start_utc == before,
		moved,
	)
	text = mail_text(USERS[1], first)
	found = re.search(r"#id=([\w-]+)&t=([\w-]+)", text)
	R.check("kg the request-received mail carries a working manage link", bool(found), text[-300:])
	frappe.set_user("Guest")
	try:
		service.cancel(found.group(1), found.group(2), "en")
		frappe.db.commit()
	finally:
		frappe.set_user("Administrator")
	doc = frappe.get_doc("Quotation", pending.name)
	R.check(
		'kg the customer\'s cancel sets the whole request Lost "Cancelled by customer" and frees every line',
		doc.status == "Lost"
		and [row.lost_reason for row in doc.lost_reasons] == ["Cancelled by customer"]
		and booking(first).status == booking(other).status == "Cancelled"
		and cells(first) == cells(other) == 0,
		(doc.status, [row.lost_reason for row in doc.lost_reasons], booking(other).status),
	)
	R.check(
		"kg ... and gets no declined mail",
		not any("declined" in s for s in mails(USERS[1], [first, other])),
		mails(USERS[1], [first, other]),
	)


# --- kh: empty cart, removed line --------------------------------------------------------------------------------


@guarded
def scenario_kh():
	from webshop.webshop.shopping_cart import cart as webshop_cart

	fixtures()
	add(USERS[0], CRANE, local_slot(81, 9), local_slot(81, 12))
	cart = cart_of(USERS[0])
	name = line(cart, CRANE).booking
	answer = as_user(USERS[0], webshop_cart.update_cart, CRANE, 0, with_items=1)
	frappe.db.commit()
	R.check(
		"kh emptying the cart deletes it (not blocked by the link), releases the hold and clears the link",
		not frappe.db.exists("Quotation", cart.name)
		and booking(name).status == "Cancelled"
		and cells(name) == 0
		and not booking(name).quotation
		and "items" in answer,
		(booking(name).status, booking(name).quotation),
	)
	add(USERS[0], CRANE, local_slot(81, 13), local_slot(81, 15))
	as_user(USERS[0], webshop_cart.update_cart, NUT, 2)
	frappe.db.commit()
	name = line(cart_of(USERS[0]), CRANE).booking
	as_user(USERS[0], webshop_cart.update_cart, CRANE, 0)
	frappe.db.commit()
	R.check(
		"kh removing the rental line of a cart releases its hold; the plain line stays",
		booking(name).status == "Cancelled"
		and cells(name) == 0
		and [row.item_code for row in cart_of(USERS[0]).items] == [NUT],
	)


# --- ki: the direct POSTs ----------------------------------------------------------------------------------------


def _session(user):
	"""`(cookie, csrf)` of a logged-in shop customer of the test server."""
	import m4

	login = m4.http_call("POST", "/api/method/login", form={"usr": user, "pwd": PASSWORDS[user]})
	sid = next(c.split(";", 1)[0] for c in login.cookies if c.startswith("sid="))
	page = m4.http_call("GET", "/cart", headers={"Cookie": sid})
	found = re.search(r'csrf_token\s*=\s*"([^"]+)"', page.text)
	return sid, found.group(1) if found else ""


def _post(session, method, form=None):
	import m4

	return m4.http_call(
		"POST",
		f"/api/method/{method}",
		form=form or {},
		headers={"Cookie": session[0], "X-Frappe-CSRF-Token": session[1]},
	)


def _breadcrumb(html):
	"""The names in the breadcrumb of a page, in order."""
	found = re.search(r'<ol class="breadcrumb".*?</ol>', html, re.DOTALL)
	return re.findall(r'itemprop="name">([^<]*)<', found.group(0)) if found else []


@guarded
def scenario_ki():
	import m4

	fixtures()
	m4.start_server()
	start, end = local_slot(82, 9), local_slot(82, 12)
	session = _session(USERS[0])
	added = _post(session, "foss_booking.shop.add_to_cart", {"item_code": CRANE, **period(start, end)})
	R.check("ki the customer adds the period over HTTP", added.status == 200, added.text[:200])
	frappe.db.rollback()
	cart = cart_of(USERS[0])
	held = line(cart, CRANE).booking
	for checkout in (0, 1):
		shop(enable_checkout=checkout, payment_gateway_account=_gateway() if checkout else "")
		orders = frappe.db.count("Sales Order")
		direct = _post(session, "webshop.webshop.shopping_cart.cart.place_order")
		frappe.db.rollback()
		now_cart = cart_of(USERS[0])
		R.check(
			f"ki checkout {'on' if checkout else 'off'}: the direct POST of place_order is refused (403), no Sales "
			"Order, the cart and its hold intact",
			direct.status == 403
			and "cannot be ordered directly" in direct.text
			and frappe.db.count("Sales Order") == orders
			and now_cart
			and now_cart.name == cart.name
			and now_cart.docstatus == 0
			and booking(held).status == "Pending confirmation"
			and cells(held) > 0,
			(direct.status, direct.text[:160]),
		)
	page = m4.http_call("GET", "/cart", headers={"Cookie": session[0]})
	R.check(
		"ki with checkout on the cart page still offers only the rental request",
		page.status == 200
		and "Send rental request" in page.text
		and not re.search(r"<button[^>]*btn-place-order", page.text),
		(page.status, re.findall(r".{80}btn-place-order.{80}", page.text)[:2]),
	)
	sent = _post(session, "webshop.webshop.shopping_cart.cart.request_for_quotation")
	frappe.db.rollback()
	R.check(
		"ki request_for_quotation over HTTP sends the rental request (submitted, the guard is whitelisted)",
		sent.status == 200 and frappe.db.get_value("Quotation", sent.json(), "docstatus") == 1,
		(sent.status, sent.text[:160]),
	)
	request_page = m4.http_call("GET", f"/quotations/{sent.json()}", headers={"Cookie": session[0]})
	R.check(
		"ki with checkout on a waiting rental request shows no Pay button on /quotations/<name>",
		request_page.status == 200
		and ("pay-for-order" not in request_page.text or "#pay-for-order{display:none" in request_page.text)
		and sent.json() in request_page.text,
		(request_page.status, re.findall(r".{60}pay-for-order.{40}", request_page.text)[:3]),
	)
	R.check(
		"ki the quotation page draws Webshop's script without a template error (the page has a customer)",
		"no such element" not in request_page.text and "customer: ''" in request_page.text,
		re.findall(r".{60}no such element.{60}", request_page.text)[:2],
	)
	# ERPNext 15 says "Пропозиції", ERPNext 16 "Комерційні пропозиції"
	for language, label in (("en", ("Quotations",)), ("uk", ("Пропозиції", "Комерційні пропозиції"))):
		page = m4.http_call(
			"GET", f"/quotations/{sent.json()}?_lang={language}", headers={"Cookie": session[0]}
		)
		R.check(
			f"ki the breadcrumb of the quotation page follows the page language ({language}: {label[0]})",
			page.status == 200 and _breadcrumb(page.text)[:1] in [[one] for one in label],
			(page.status, _breadcrumb(page.text)),
		)
	lists = {
		path: m4.http_call("GET", path, headers={"Cookie": session[0]}).status
		for path in ("/quotations", "/orders", "/invoices")
	}
	route = frappe.db.get_value("Website Item", {"item_code": CRANE}, "route")
	lists[f"/{route}?doctype=x"] = m4.http_call(
		"GET", f"/{route}?doctype=x", headers={"Cookie": session[0]}
	).status
	R.check(
		"ki the list pages of the portal and a product page with a doctype in the URL are served (their breadcrumb has no label)",
		set(lists.values()) == {200},
		lists,
	)
	shop(enable_checkout=0, payment_gateway_account="")
	plain = _session(USERS[1])
	_post(plain, "webshop.webshop.shopping_cart.cart.update_cart", {"item_code": NUT, "qty": 2})
	other = _post(plain, "webshop.webshop.shopping_cart.cart.place_order")
	frappe.db.rollback()
	R.check(
		"ki a cart without a rental reaches Webshop's own place_order (its own refusal, not ours)",
		other.status != 403 and "cannot be ordered directly" not in other.text and "Address" in other.text,
		(other.status, other.text[:200]),
	)
	plain_request = _post(plain, "webshop.webshop.shopping_cart.cart.request_for_quotation")
	frappe.db.rollback()
	R.check(
		"ki ... and Webshop's own request_for_quotation",
		plain_request.status == 200
		and frappe.db.get_value("Quotation", plain_request.json(), "docstatus") == 1,
		plain_request.text[:160],
	)
	taken = _post(plain, "foss_booking.shop.add_to_cart", {"item_code": HALL, **period(start, end)})
	again = _post(session, "foss_booking.shop.add_to_cart", {"item_code": HALL, **period(start, end)})
	frappe.db.rollback()
	R.check(
		"ki a taken period is HTTP 409 with a neutral message",
		taken.status == 200 and again.status == 409 and "This period is not available" in again.text,
		(taken.status, again.status, again.text[:200]),
	)
	_page_language(session)


def _page_language(session):
	"""The picker sends `_lang`: the quote row and the language of the booker follow the page, not the profile."""
	later = period(local_slot(84, 9), local_slot(84, 12))
	frappe.db.set_value("User", USERS[0], "language", "en")
	was_enabled = frappe.db.get_value("Language", "uk", "enabled")
	frappe.db.set_value("Language", "uk", "enabled", 1)
	frappe.db.commit()
	try:
		own = _post(session, "foss_booking.shop.quote", {"item_code": CRANE, **later}).json()
		page = _post(session, "foss_booking.shop.quote", {"item_code": CRANE, **later, "_lang": "uk"}).json()
		billed = lambda answer: next(
			(t for t in answer.get("lines", []) if t.startswith(("Billed", "До оплати"))), ""
		)
		R.check(
			"ki the quote of a profile in English follows the page language: English without it, Ukrainian with _lang uk",
			billed(own).startswith("Billed: 3 h at") and billed(page).startswith("До оплати: 3 год по"),
			(billed(own), billed(page)),
		)
		added = _post(session, "foss_booking.shop.add_to_cart", {"item_code": CRANE, **later, "_lang": "uk"})
		frappe.db.rollback()
		cart = cart_of(USERS[0])
		held = booking(line(cart, CRANE).booking) if cart and line(cart, CRANE) else None
		R.check(
			"ki add_to_cart with _lang uk: the booker of a profile in English is a Ukrainian speaker (the mails follow)",
			added.status == 200 and held and held.booker_language == "uk",
			(added.status, held and held.booker_language),
		)
	finally:
		frappe.db.set_value("Language", "uk", "enabled", was_enabled)
		frappe.db.commit()


# --- kj: two customers race --------------------------------------------------------------------------------------


def _racer(index, site, sites_path, barrier, jobs, queue):
	connect(site, sites_path)
	from foss_booking import shop as app

	user = USERS[index]
	for job in jobs:
		frappe.set_user(user)
		frappe.local.lang = "en"
		barrier.wait(timeout=120)
		try:
			app.add_to_cart(HALL, **job["period"])
			frappe.db.commit()
			outcome = {"ok": True}
		except Exception as error:  # noqa: BLE001 - reported to the parent
			frappe.db.rollback()
			outcome = {
				"ok": False,
				"kind": type(error).__name__,
				"status": getattr(error, "http_status_code", 0),
			}
		queue.put((index, job["id"], outcome))
	frappe.destroy()


@guarded
def scenario_kj():
	from webshop.webshop.shopping_cart import cart as webshop_cart

	fixtures()
	for user in USERS:  # each customer has a cart already: the two adds meet only at the cell table
		as_user(user, webshop_cart.update_cart, NUT, 1)
	frappe.db.commit()
	rounds = 5
	jobs = [{"id": r, "period": period(local_slot(84 + r, 9), local_slot(84 + r, 12))} for r in range(rounds)]
	ctx = multiprocessing.get_context("spawn")
	barrier, queue = ctx.Barrier(2), ctx.Queue()
	workers = [ctx.Process(target=_racer, args=(i, SITE, SITES, barrier, jobs, queue)) for i in range(2)]
	started = time.time()
	for process in workers:
		process.start()
	results = {}
	for _ in range(2 * rounds):
		_index, job, outcome = queue.get(timeout=300)
		results.setdefault(job, []).append(outcome)
	for process in workers:
		process.join(timeout=60)
	frappe.db.rollback()
	for r in range(rounds):
		wins = [o for o in results[r] if o["ok"]]
		losses = [o for o in results[r] if not o["ok"]]
		R.check(
			f"kj round {r}: two customers, one hall, the same period at the same moment: one wins, the other 409",
			len(wins) == 1 and len(losses) == 1 and losses[0]["status"] == 409,
			results[r],
		)
	held = frappe.db.sql(
		"""select b.name, (select count(*) from `tabBooking Slot Cell` c where c.booking = b.name)
		from `tabBooking` b join `tabBooking Offer` o on o.name = b.offer
		where o.title = 'ZZ Shop Hall' and b.status = 'Pending confirmation'"""
	)
	lines = {
		line(cart_of(user), HALL).booking for user in USERS if cart_of(user) and line(cart_of(user), HALL)
	}
	R.check(
		"kj no stray hold: every active hold has its cells and is the hall line of a cart (a later win replaced it)",
		held and all(count for _name, count in held) and {name for name, _count in held} == lines,
		(held, lines),
	)
	print(f"TIMING kj {time.time() - started:.1f}s")


# --- kk: a hold that ran out in the cart --------------------------------------------------------------------------


@guarded
def scenario_kk():
	from webshop.webshop.shopping_cart.cart import get_cart_quotation

	fixtures()
	start, end = local_slot(90, 9), local_slot(90, 12)
	add(USERS[0], HALL, start, end)
	old = line(cart_of(USERS[0]), HALL).booking
	frappe.db.set_value("Booking", old, "hold_expires_at", now_db() - timedelta(minutes=1))
	frappe.db.commit()
	html = frappe.render_template(
		"templates/includes/cart/cart_items.html", as_user(USERS[0], get_cart_quotation)
	)
	R.check("kk the cart says that the period is no longer held", "data-fb-lapsed" in html)
	request = send_request(USERS[0])
	new = line(request, HALL).booking
	R.check(
		"kk the request holds the free period again (a new Booking) and goes out",
		request.docstatus == 1
		and new != old
		and booking(new).owner_pending_since
		and cells(new) > 0
		and cells(old) == 0,
		(request.docstatus, new, old),
	)
	add(USERS[1], HALL, local_slot(91, 9), local_slot(91, 12))
	lapsed = line(cart_of(USERS[1]), HALL).booking
	from foss_booking.booking_core import jobs

	frappe.db.set_value("Booking", lapsed, "hold_expires_at", now_db() - timedelta(minutes=1))
	frappe.db.commit()
	jobs.expire_holds()
	add(USERS[0], HALL, local_slot(91, 10), local_slot(91, 13))  # another customer takes the time meanwhile
	refused = refusal(lambda: send_request(USERS[1]))
	R.check(
		"kk when the time was taken meanwhile the request is refused (409): choose another period",
		refused
		and refused[1] == 409
		and "no longer available" in refused[2]
		and cart_of(USERS[1]).docstatus == 0,
		refused,
	)


# --- kl: the cart page renders for plain, rental and mixed carts --------------------------------------------------

TEMPLATE_WARNING = "Booking: Webshop cart templates win over the rental cart"


@guarded
def scenario_kl():
	import m4

	from foss_booking import install

	fixtures()
	m4.start_server()
	errors = frappe.db.count("Error Log", {"method": TEMPLATE_WARNING})
	install.check_cart_templates()
	R.check(
		"kl our cart templates win over Webshop's on this site (no warning logged)",
		frappe.db.count("Error Log", {"method": TEMPLATE_WARNING}) == errors,
	)
	plain, mixed = _session(USERS[0]), _session(USERS[1])
	_post(plain, "webshop.webshop.shopping_cart.cart.update_cart", {"item_code": NUT, "qty": 2})
	page = m4.http_call("GET", "/cart", headers={"Cookie": plain[0]})
	R.check(
		"kl a plain-only cart page renders with Webshop's own rows and button",
		page.status == 200
		and "number-spinner" in page.text
		and "data-fb-period" not in page.text
		and "Send rental request" not in page.text,
		page.status,
	)
	edited = _post(
		plain, "webshop.webshop.shopping_cart.cart.update_cart", {"item_code": NUT, "qty": 3, "with_items": 1}
	)
	R.check(
		"kl the cart page's +/- on a plain cart answers (with_items)", edited.status == 200, edited.text[:200]
	)
	shop(enable_checkout=1, payment_gateway_account=_gateway())
	page = m4.http_call("GET", "/cart", headers={"Cookie": plain[0]})
	R.check(
		"kl with checkout on a plain-only cart page renders with Webshop's own Place Order button",
		page.status == 200 and "btn-place-order" in page.text and "Send rental request" not in page.text,
		page.status,
	)
	shop(enable_checkout=0, payment_gateway_account="")
	start, end = local_slot(96, 9), local_slot(96, 12)
	added = _post(mixed, "foss_booking.shop.add_to_cart", {"item_code": CRANE, **period(start, end)})
	page = m4.http_call("GET", "/cart", headers={"Cookie": mixed[0]})
	R.check(
		"kl a rental-only cart page shows the period, hides +/- of the line and offers the rental request",
		added.status == 200
		and page.status == 200
		and "data-fb-period" in page.text
		and ".number-spinner{visibility:hidden}" in page.text
		and "Send rental request" in page.text,
		(added.status, page.status),
	)
	_post(mixed, "webshop.webshop.shopping_cart.cart.update_cart", {"item_code": NUT, "qty": 2})
	page = m4.http_call("GET", "/cart", headers={"Cookie": mixed[0]})
	R.check(
		"kl a mixed cart page renders both lines, the period once and the rental request",
		page.status == 200
		and page.text.count("data-fb-period") == 1
		and NUT in page.text
		and "Send rental request" in page.text,
		page.status,
	)
	edited = _post(
		mixed, "webshop.webshop.shopping_cart.cart.update_cart", {"item_code": NUT, "qty": 3, "with_items": 1}
	)
	R.check(
		"kl the cart page's +/- on a mixed cart answers (with_items)", edited.status == 200, edited.text[:200]
	)
	frappe.db.rollback()
	held = line(cart_of(USERS[1]), CRANE).booking
	removed = _post(
		mixed,
		"webshop.webshop.shopping_cart.cart.update_cart",
		{"item_code": CRANE, "qty": 0, "with_items": 1},
	)
	frappe.db.rollback()
	R.check(
		"kl removing the rental line of a mixed cart from the cart page answers and releases the hold",
		removed.status == 200
		and booking(held).status == "Cancelled"
		and [row.item_code for row in cart_of(USERS[1]).items] == [NUT],
		(removed.status, booking(held).status),
	)


# --- km: the price tiers (FB-5) ----------------------------------------------------------------------------------

TIERS = (
	("Day", 24, 800),
	("Week", 168, 4000),
	("Month", 720, 12000),
)  # unit, its hours, its price (the hour: 100)
MADE_UNITS = []


def _price_block(body):
	"""The shop's own price block of a product page (Webshop's `product-price`)."""
	start = body.index('class="product-price"')
	return body[start : body.index("</div>", start)]


def _pricing_rule(title, **values):
	return frappe.get_doc(
		{
			"doctype": "Pricing Rule",
			"title": title,
			"apply_on": "Item Code",
			"items": [{"item_code": CRANE}],
			"selling": 1,
			"rate_or_discount": "Discount Percentage",
			"company": frappe.defaults.get_global_default("company"),
			**values,
		}
	).insert(ignore_permissions=True)


@guarded
def _km():
	"""One crane with an hourly, day, week and month price; a rental of 1 week + 2 days + 3 h (219 h = 5900 at these prices,
	against 21900 by the hour) through the quote, the cart, the request, the Sales Order and the product page; then the
	same with a 10 percent Pricing Rule, in the cart and on a Desk Quotation; then the hourly price edited in the Desk."""
	from decimal import Decimal
	from html import escape

	import m4
	from erpnext.selling.doctype.quotation.quotation import make_sales_order
	from erpnext.utilities.product import get_price
	from frappe.utils import flt, fmt_money

	from foss_booking import orders as app_orders
	from foss_booking import shop as app
	from foss_booking.rental import pricing, rates

	fixtures()
	m4.start_server()
	m4.reset_counters()
	company = frappe.defaults.get_global_default("company")
	currency = frappe.db.get_value("Price List", PRICES, "currency")
	# the tier units are in the Item's UOM table with their hours (ERPNext has Day and Week, the owner makes Month)
	for uom, _hours, _rate in TIERS:
		if not frappe.db.exists("UOM", uom):
			frappe.get_doc({"doctype": "UOM", "uom_name": uom, "must_be_whole_number": 0}).insert(
				ignore_permissions=True
			)
			MADE_UNITS.append(uom)
	item = frappe.get_doc("Item", CRANE)
	for uom, hours, _rate in TIERS:
		item.append("uoms", {"uom": uom, "conversion_factor": hours})
	item.save(ignore_permissions=True)
	for uom, _hours, rate in TIERS:
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": CRANE,
				"price_list": PRICES,
				"price_list_rate": rate,
				"uom": uom,
			}
		).insert(ignore_permissions=True)
	frappe.db.commit()
	factors = frappe.get_all(
		"UOM Conversion Detail", filters={"parent": CRANE}, fields=["uom", "conversion_factor"]
	)
	prices = frappe.get_all(
		"Item Price", filters={"item_code": CRANE, "price_list": PRICES}, fields=["uom", "price_list_rate"]
	)
	R.check(
		"km the crane has four prices (hour, day, week, month) and each tier unit is in its UOM table with its hours",
		sorted(row.price_list_rate for row in prices) == [100, 800, 4000, 12000]
		and {row.uom: row.conversion_factor for row in factors}.items()
		>= {uom: hours for uom, hours, _rate in TIERS}.items(),
		(prices, factors),
	)

	# the rental: 1 week + 2 days + 3 h
	hours, total = 219, Decimal(5900)
	start = local_slot(93, 9)
	args = period(start, start + timedelta(hours=hours))
	places = rates.field_places("rate", currency)
	effective = float(pricing.effective_rate(total, hours, places))
	bound = (
		hours * 0.5 * 10**-places + 0.005
	)  # the line's rate is rounded to the rate field (owner decision F8)
	ruled_bound = (
		hours * 10**-places + 0.01
	)  # two roundings: the tier rate, then the rate the rule makes of it
	quoted = as_user(USERS[0], app.quote, CRANE, **args)
	billed = next(text for text in quoted["lines"] if text.startswith("Billed"))
	add(USERS[0], CRANE, start, start + timedelta(hours=hours))
	cart = cart_of(USERS[0])
	row = line(cart, CRANE)
	R.check(
		"km the cart line is the 219 billable hours at the effective rate of 1 week + 2 days + 3 h, as list rate and as rate",
		row.qty == hours
		and row.price_list_rate == row.rate == effective
		and row.amount == flt(hours * row.rate, row.precision("amount"))
		and abs(row.amount - float(total)) <= bound,
		(row.qty, row.price_list_rate, row.rate, row.amount),
	)

	R.check(
		"km the quote names the units and says the amount the line holds",
		billed.startswith("Billed: 1 week + 2 days + 3 h = ")
		and fmt_money(row.amount, currency=cart.currency) in billed,
		(billed, row.amount),
	)
	route = frappe.db.get_value("Website Item", {"item_code": CRANE}, "route")
	page = m4.http_call("GET", f"/{route}")
	cards = _inner(page.text, "data-fb-tiers") or ""
	R.check(
		"km the product page has a card for the day, week and month price in the shop's money and the shop's own price block shows the hour",
		page.status == 200
		and all(
			escape(fmt_money(rate, currency=currency)) in cards and name in cards
			for name, rate in (("Per 1 day", 800), ("Per 1 week", 4000), ("Per 1 month", 12000))
		)
		and fmt_money(100, currency=currency) in _price_block(page.text),
		(page.status, cards[:300]),
	)
	request = send_request(USERS[0])
	mine = line(request, CRANE)
	R.check(
		"km the request keeps the line (quantity, rate, amount) and its total is the amount of the quote",
		request.docstatus == 1
		and (mine.qty, mine.rate, mine.amount) == (row.qty, row.rate, row.amount)
		and request.total == row.amount,
		(mine.qty, mine.rate, mine.amount, request.total),
	)
	so = make_sales_order(request.name)
	so.delivery_date = so.delivery_date or frappe.utils.nowdate()
	so.insert()
	so.submit()
	frappe.db.commit()
	R.check(
		"km Create > Sales Order keeps the quoted line: a line taken over from a quotation is not priced again",
		(so.items[0].qty, so.items[0].rate, so.items[0].amount) == (row.qty, row.rate, row.amount)
		and so.total == row.amount,
		(so.items[0].qty, so.items[0].rate, so.items[0].amount, so.total),
	)

	# a Pricing Rule on top of the tier price (the cart clears the line and ERPNext fetches the rule again)
	rule = _pricing_rule("ZZ Shop tier 10 percent", discount_percentage=10)
	frappe.db.commit()
	try:
		quoted = as_user(USERS[1], app.quote, CRANE, **args)
		billed = next(text for text in quoted["lines"] if text.startswith("Billed"))
		add(USERS[1], CRANE, start, start + timedelta(hours=hours))
		ruled_cart = cart_of(USERS[1])
		ruled = line(ruled_cart, CRANE)
		R.check(
			"km a Pricing Rule on the cart line works on the tier price (list rate = tier rate, 10 percent off it), not on the hourly one",
			ruled.price_list_rate == effective
			and abs(ruled.rate - effective * 0.9) <= 0.5 * 10**-places + 1e-9
			and abs(ruled.amount - float(total) * 0.9) <= ruled_bound
			and ruled.pricing_rules
			and ruled.amount < 0.9 * 100 * hours,  # the rule on the hourly price would be 19710
			(ruled.price_list_rate, ruled.rate, ruled.amount, ruled.pricing_rules),
		)
		R.check(
			"km ... the quote says the amount of that line",
			billed.startswith("Billed: 1 week + 2 days + 3 h = ")
			and fmt_money(ruled.amount, currency=ruled_cart.currency) in billed,
			(billed, ruled.amount),
		)
		zone = app_orders._system_zone()
		# both crane units are held until the period ends: the Desk Quotation starts a day after it
		later = start + timedelta(hours=hours, days=1)
		desk = frappe.get_doc(
			{
				"doctype": "Quotation",
				"quotation_to": "Customer",
				"party_name": request.party_name,
				"order_type": "Sales",
				"company": request.company,
				"selling_price_list": PRICES,  # the Desk form sets it when the customer is chosen
				"items": [
					{
						"item_code": CRANE,
						"qty": 1,
						"rental_start": later.astimezone(zone).replace(tzinfo=None),
						"rental_end": (later + timedelta(hours=hours)).astimezone(zone).replace(tzinfo=None),
					}
				],
			}
		).insert()
		frappe.db.commit()
		desked = desk.items[0]
		R.check(
			"km a Desk Quotation with the rule: the same tier price with the rule on it",
			desked.qty == hours
			and desked.price_list_rate == effective
			and abs(desked.amount - float(total) * 0.9) <= ruled_bound,
			(desked.qty, desked.price_list_rate, desked.rate, desked.amount),
		)
	finally:
		frappe.delete_doc("Pricing Rule", rule.name, force=True, ignore_permissions=True)
		frappe.db.commit()

	# the hourly price is edited in the Desk: Webshop's price block must still show it (it takes the first row of the list)
	hourly = next(
		row.name
		for row in frappe.get_all(
			"Item Price", filters={"item_code": CRANE, "price_list": PRICES}, fields=["name", "uom"]
		)
		if row.uom not in {uom for uom, _h, _r in TIERS}
	)
	edited = frappe.get_doc("Item Price", hourly)
	edited.price_list_rate = 110
	edited.save(ignore_permissions=True)
	frappe.db.commit()
	group = frappe.db.get_single_value("Webshop Settings", "default_customer_group")
	info = get_price(CRANE, PRICES, group, company)
	first = frappe.get_all("Item Price", filters={"item_code": CRANE, "price_list": PRICES}, fields=["name"])[
		0
	]
	from frappe.website.utils import clear_website_cache

	clear_website_cache()
	page = m4.http_call("GET", f"/{route}")
	block = _price_block(page.text)
	R.check(
		"km after the hourly price is edited in the Desk it is still the first Item Price and the price Webshop shows",
		first.name == hourly
		and info.price_list_rate == 110
		and fmt_money(110, currency=currency) in block
		and fmt_money(800, currency=currency) not in block,
		(first.name, hourly, info.price_list_rate, block[:300]),
	)
	day = frappe.get_doc("Item Price", {"item_code": CRANE, "price_list": PRICES, "uom": "Day"})
	day.price_list_rate = 900
	day.save(ignore_permissions=True)
	frappe.db.commit()
	R.check(
		"km ... and when a tier price is edited",
		get_price(CRANE, PRICES, group, company).price_list_rate == 110,
	)


def scenario_km():
	try:
		_km()
	finally:  # after the teardown: the Item that used the unit is gone
		for uom in MADE_UNITS:
			if frappe.db.exists("UOM", uom):
				frappe.delete_doc("UOM", uom, force=True, ignore_permissions=True)
		MADE_UNITS.clear()
		frappe.db.commit()


# --- kn: the online payment of an approved order -----------------------------------------------------------------

ORDER_PAGE_WARNING = "Booking: the order page of another app wins over the payment page"
PAY_METHOD = "erpnext.accounts.doctype.payment_request.payment_request.make_payment_request"


def _kn_order(user, week):
	"""A rental request of `user` approved by the owner: `(request, Sales Order)`, the order submitted (Create > Sales
	Order + Submit, as `kf`)."""
	from erpnext.selling.doctype.quotation.quotation import make_sales_order

	add(user, CRANE, local_slot(week, 9), local_slot(week, 12))
	request = send_request(user)
	so = make_sales_order(request.name)
	so.delivery_date = so.delivery_date or frappe.utils.nowdate()
	so.insert()
	so.submit()
	frappe.db.commit()
	return request, so


def _saved_defaults():
	return json.loads(frappe.defaults.get_global_default(DEFAULTS_KEY) or "[]")


def _defaults_off():
	"""No Payment Gateway Account is the default one of the site. The names are kept in a Default of the site (durable:
	a run that died before its `teardown` is repaired by the `teardown` at the start of the next one)."""
	names = frappe.get_all("Payment Gateway Account", filters={"is_default": 1}, pluck="name")
	saved = _saved_defaults()
	saved.extend(name for name in names if name not in saved)
	frappe.defaults.set_global_default(DEFAULTS_KEY, json.dumps(saved))
	for name in names:
		frappe.db.set_value("Payment Gateway Account", name, "is_default", 0)
	frappe.db.commit()


def _offline_gateway():
	"""The offline gateway: a WayForPay Settings record with a throw-away secret made here (it is never printed, logged
	or stored anywhere else). Saving it makes the Payment Gateway and, through ERPNext's hook, its bank account and its
	default Payment Gateway Account. Returns the name of that account (None when it was not made)."""
	settings = frappe.get_doc(
		{
			"doctype": "WayForPay Settings",
			"gateway_name": WAYFORPAY_NAME,
			"merchant_account": "zz_kn_merchant",
			"merchant_domain_name": "shop.example",
			"merchant_secret_key": secrets.token_urlsafe(24),
		}
	)
	settings.flags.ignore_mandatory = True
	settings.insert(ignore_permissions=True)
	frappe.db.commit()
	name = frappe.db.get_value("Payment Gateway Account", {"payment_gateway": WAYFORPAY})
	if name:
		frappe.db.set_value("Payment Gateway Account", name, "is_default", 1)
		frappe.db.commit()
	return name


def _pay_form(html):
	import m4

	return m4.hidden(html, "data-fb-pay")


def _has_pay(html):
	"""A Pay control in the page: Webshop's button, our form or a link that calls the endpoint. Webshop inlines its
	order.js into every order page and that script names `make_payment_request` (the loyalty points), and the style
	that hides the button names `#pay-for-order`: only the markup `id="pay-for-order"` and the call `...?` count."""
	return 'id="pay-for-order"' in html or "data-fb-pay" in html or "make_payment_request?" in html


def _requests(reference):
	frappe.db.rollback()
	return frappe.get_all(
		"Payment Request",
		filters={"reference_name": reference},
		fields=[
			"name",
			"docstatus",
			"status",
			"grand_total",
			"email_to",
			"payment_gateway",
			"reference_doctype",
			"party",
		],
		order_by="creation",
	)


def _press(session, doctype, name, csrf="", **extra):
	"""The POST of the Pay form of a browser: the form fields only, the session cookie and no header."""
	import m4

	form = {"dn": name, "dt": doctype, "submit_doc": "1", "order_type": "Shopping Cart", **extra}
	if csrf:
		form["csrf_token"] = csrf
	return m4.http_call("POST", f"/api/method/{PAY_METHOD}", form=form, headers={"Cookie": session[0]})


def _order_page(session, route, name):
	import m4

	return m4.http_call("GET", f"/{route}/{name}", headers={"Cookie": session[0]})


def _simulate_payment(request_name, user="Administrator"):
	"""The gateway's good news about a Payment Request (what its controller calls), as `user`; the answer of the
	method (Webshop's redirect) or None. The data is committed."""
	frappe.db.rollback()
	frappe.set_user(user)
	try:
		return frappe.get_doc("Payment Request", request_name).run_method(
			"on_payment_authorized", "Completed"
		)
	finally:
		frappe.set_user("Administrator")
		frappe.db.commit()


def _entries_of(order):
	"""The submitted Payment Entries of the order. The entry of a shop-cart order ends up on the automatic Sales Invoice
	(its references name the invoice, not the order), so both are searched."""
	references = [order, *(row.name for row in _invoices_of(order))]
	parents = frappe.get_all(
		"Payment Entry Reference", filters={"reference_name": ["in", references]}, pluck="parent"
	)
	return frappe.get_all(
		"Payment Entry",
		filters={"name": ["in", parents or [""]], "docstatus": 1},
		fields=["name", "paid_amount", "reference_no"],
	)


def _invoices_of(order):
	frappe.db.rollback()
	parents = frappe.get_all("Sales Invoice Item", filters={"sales_order": order}, pluck="parent")
	return frappe.get_all(
		"Sales Invoice",
		filters={"name": ["in", parents or [""]], "docstatus": 1},
		fields=["name", "grand_total", "outstanding_amount"],
	)


@guarded
def scenario_kn():
	from urllib.parse import urlsplit

	import m4

	fixtures()
	m4.start_server()
	currency = frappe.db.get_value(
		"Company", frappe.defaults.get_global_default("company"), "default_currency"
	)
	# the sessions first: with checkout on and no gateway a login of Webshop fails (AGENTS.md), a session already made does not
	first, other = _session(USERS[0]), _session(USERS[1])
	errors = frappe.db.count("Error Log", {"method": ORDER_PAGE_WARNING})
	from foss_booking import install, payment

	install.check_cart_templates()
	R.check(
		"kn our order page wins over Webshop's on this site (no warning logged)",
		frappe.db.count("Error Log", {"method": ORDER_PAGE_WARNING}) == errors,
	)

	# ---- payment NOT configured: the plain request flow, no Pay, no error, no link in the mail --------------------
	request1, so1 = _kn_order(USERS[0], 83)
	booking1 = request1.items[0].booking
	R.check(
		"kn the Sales Order of the approved request is a Shopping Cart order (the automatic invoice depends on it)",
		so1.order_type == "Shopping Cart" and so1.docstatus == 1,
		(so1.order_type, so1.docstatus),
	)
	R.check(
		"kn payment not configured: the approval mail names no order",
		bool(mail_text(USERS[0], booking1))
		and bool(mail_text(USERS[0], booking1, "html"))
		and "/orders/" not in mail_text(USERS[0], booking1)
		and "/orders/" not in mail_text(USERS[0], booking1, "html"),
		mail_text(USERS[0], booking1)[:200],
	)
	states = (
		("checkout off", {"enable_checkout": 0, "payment_gateway_account": ""}, None),
		("checkout on, a gateway without its settings record", {"enable_checkout": 1}, "no settings"),
		("checkout on, the gateway account is not the default one", {"enable_checkout": 1}, "not default"),
	)
	for label, values, how in states:
		if how:
			account = _gateway()
			values = {**values, "payment_gateway_account": account}
			_defaults_off()
			if how == "no settings":
				frappe.db.set_value("Payment Gateway Account", account, "is_default", 1)
				frappe.db.commit()
		shop(**values)
		page = _order_page(first, "orders", so1.name)
		R.check(
			f"kn {label}: the order page is the plain page (200), no Pay, no form, no error",
			page.status == 200 and so1.name in page.text and not _has_pay(page.text),
			(page.status, re.findall(r".{60}pay-for-order.{40}", page.text)[:2]),
		)
	R.check(
		"kn ... and the POST of a Pay form is not offered a Payment Request by our page (none made)",
		not _requests(so1.name),
	)

	# ---- payment configured: the offline gateway --------------------------------------------------------------
	if "wayforpay" not in frappe.get_installed_apps() or currency not in ("UAH", "USD", "EUR"):
		R.skip(
			"kn the paid half (the Pay form, the press, the payment)",
			f"needs the test app wayforpay (installed: {'wayforpay' in frappe.get_installed_apps()}) "
			f"and a company in UAH, USD or EUR (this one: {currency})",
		)
		return
	_defaults_off()
	account = _offline_gateway()
	R.check("kn the offline gateway made its default Payment Gateway Account", bool(account), account)
	if not account:
		return
	shop(enable_checkout=1, payment_gateway_account=account, payment_success_url="Orders")

	if not payment.portal_payment_path():
		# ERPNext before 15.126 (no `get_portal_payment_args`): a customer cannot pay, so the site behaves as a plain request
		# even with everything else set up (the shape of qa: 15.125)
		page = _order_page(first, "orders", so1.name)
		request2, so2 = _kn_order(USERS[0], 85)
		booking2 = request2.items[0].booking
		text, html = mail_text(USERS[0], booking2), mail_text(USERS[0], booking2, "html")
		R.check(
			"kn no portal payment path (ERPNext < 15.126): the page has no Pay and the approval mail no order link",
			page.status == 200
			and not _has_pay(page.text)
			and bool(text)
			and bool(html)  # a mail that was not found would pass the two absences below
			and "/orders/" not in text
			and "/orders/" not in html,
			(page.status, so2.name),
		)
		import erpnext

		R.skip(
			"kn the Pay form, the mail link, the press, the refusals and the payment",
			f"ERPNext < 15.126 has no portal payment path (this one is {erpnext.__version__})",
		)
		return

	page = _order_page(first, "orders", so1.name)
	form = _pay_form(page.text)
	R.check(
		"kn configured: the customer's own Sales Order page has ONE Pay form that posts to the endpoint of ERPNext",
		page.status == 200
		and page.text.count("data-fb-pay") == 1
		and form.get("dn") == so1.name
		and form.get("dt") == "Sales Order"
		and form.get("submit_doc") == "1"
		and form.get("order_type") == "Shopping Cart"
		and bool(form.get("csrf_token"))
		and f'action="/api/method/{PAY_METHOD}" method="post"' in page.text
		and f"{PAY_METHOD}?" not in page.text
		and bool(re.search(r'src="/assets/foss_booking/js/order_pay\.js\?v=[0-9a-f]{10}"', page.text)),
		(page.status, form),
	)
	quotation_page = _order_page(first, "quotations", request1.name)
	R.check(
		"kn ... the Quotation of the request shows no Pay (hidden, never a form)",
		quotation_page.status == 200
		and "data-fb-pay" not in quotation_page.text
		and (
			"pay-for-order" not in quotation_page.text or "#pay-for-order{display:none" in quotation_page.text
		),
		quotation_page.status,
	)
	foreign = _order_page(other, "orders", so1.name)
	R.check(
		"kn ... another customer is refused the page of this order (403), no form",
		foreign.status == 403 and not _has_pay(foreign.text),
		foreign.status,
	)

	# ---- an order approved while payment is configured: the mail links it ------------------------------------------
	request2, so2 = _kn_order(USERS[0], 85)
	booking2 = request2.items[0].booking
	pay_html, pay_text = mail_text(USERS[0], booking2, "html"), mail_text(USERS[0], booking2)
	R.check(
		"kn configured: the approval mail has the link to the order page (and nothing technical)",
		bool(re.search(rf'<a\b[^>]*\bhref="[^"]*/orders/{so2.name}"[^>]*>[^<]+</a>', pay_html)),
		pay_html[:300],
	)
	R.check(
		"kn ... and its text part has the address of the order page, so a client without HTML can pay",
		bool(re.search(rf"https?://\S*/orders/{so2.name}\b", pay_text)),
		pay_text[-400:],
	)

	# ---- the press, the refusals and the payment (ERPNext 15.126 and later: the portal payment path) ---------------

	# refusals: no Payment Request may come of them
	token = form["csrf_token"]
	other_token = other[1]  # the token of the other customer's own session
	for label, call in (
		("another customer", lambda: _press(other, "Sales Order", so1.name, other_token)),
		("a Quotation", lambda: _press(first, "Quotation", request1.name, token)),
		("no CSRF token (the session has rendered a page)", lambda: _press(first, "Sales Order", so1.name)),
	):
		answer = call()
		R.check(
			f"kn the POST is refused for {label}: no redirect, no Payment Request",
			answer.status >= 400
			and (
				label != "another customer" or answer.status == 403
			)  # ERPNext's PermissionError, not a missing right
			and not _requests(so1.name)
			and not _requests(request1.name),
			(answer.status, answer.text[:160]),
		)

	# the press: a 302 to the page of the gateway, one Payment Request for the whole outstanding amount
	answer = _press(first, "Sales Order", so1.name, token)
	made = _requests(so1.name)
	expected = round(float(so1.rounded_total or so1.grand_total) - float(so1.advance_paid or 0), 2)
	R.check(
		"kn the press of Pay is a 302 to the checkout page of the gateway of this site",
		answer.status == 302 and "/wayforpay_checkout?order=" in answer.headers.get("location", ""),
		(answer.status, answer.headers.get("location")),
	)
	R.check(
		"kn ... one submitted Payment Request for exactly the outstanding amount, of this customer and gateway",
		len(made) == 1
		and made[0].docstatus == 1
		and abs(made[0].grand_total - expected) < 0.005
		and made[0].payment_gateway == WAYFORPAY
		and made[0].reference_doctype == "Sales Order"
		and made[0].party == so1.customer,
		(made, expected),
	)
	R.check(
		"kn ... the payer is the customer who pressed Pay, not the staff user who made the order",
		bool(made) and made[0].email_to == USERS[0] and so1.owner != USERS[0],
		(made[0].email_to if made else None, so1.owner),
	)
	where = urlsplit(answer.headers.get("location", ""))
	gateway_page = m4.http_call("GET", f"{where.path}?{where.query}", headers={"Cookie": first[0]})
	R.check(
		"kn ... the checkout page of the gateway opens (200) and sends the payer to the gateway",
		gateway_page.status == 200 and "wayforpay" in gateway_page.text.lower(),
		gateway_page.status,
	)

	# the consequences of an unpaid press: a second press cancels the unpaid request and makes a new one for the same amount
	# (`make_payment_request` calls `cancel_old_payment_requests` for a Shopping Cart order with no request in an
	# advanced stage); nothing was paid, so no Payment Entry
	first_request = made[0].name if made else None
	again = _press(first, "Sales Order", so1.name, token)
	requests = _requests(so1.name)
	current = [row for row in requests if row.docstatus == 1]
	R.check(
		"kn pressing Pay again cancels the unpaid request and makes a new one for the same amount",
		again.status == 302
		and len(requests) == 2
		and [row.name for row in requests if row.docstatus == 2] == [first_request]
		and len(current) == 1
		and current[0].name != first_request
		and abs(current[0].grand_total - expected) < 0.005
		and not _entries_of(so1.name),
		(again.status, [(row.name, row.docstatus, row.grand_total) for row in requests]),
	)
	refused = refusal(lambda: frappe.get_doc("Sales Order", so1.name).cancel())
	R.check(
		"kn an unpaid Payment Request blocks cancelling the Sales Order",
		refused is not None and frappe.db.get_value("Sales Order", so1.name, "docstatus") == 1,
		refused,
	)
	open_request = next(row for row in _requests(so1.name) if row.docstatus == 1)
	frappe.get_doc("Payment Request", open_request.name).cancel()
	frappe.db.commit()
	frappe.get_doc("Sales Order", so1.name).cancel()
	frappe.db.commit()
	R.check(
		"kn ... after the request is cancelled the order can be cancelled",
		frappe.db.get_value("Sales Order", so1.name, "docstatus") == 2,
	)

	# ---- the payment of an order approved while payment is configured ---------------------------------------------
	page2 = _order_page(first, "orders", so2.name)
	press = _press(first, "Sales Order", so2.name, _pay_form(page2.text).get("csrf_token", ""))
	pending = next((row for row in _requests(so2.name) if row.docstatus == 1), None)
	R.check(
		"kn the press on the second order is a 302 and one Payment Request", press.status == 302 and pending
	)
	if not pending:
		return
	for label, user, switch in (
		("the payer is a Guest", "Guest", None),
		("Webshop is disabled", "Administrator", {"enabled": 0}),
	):
		if switch:
			shop(**switch)
		answer = _simulate_payment(pending.name, user)
		if switch:
			shop(enabled=1)
		R.check(
			f"kn caveat: when {label} the gateway's news books nothing (no Payment Entry, no invoice)",
			answer is None and not _entries_of(so2.name) and not _invoices_of(so2.name),
			(answer, _entries_of(so2.name)),
		)
	answer = _simulate_payment(pending.name)
	entries, invoices = _entries_of(so2.name), _invoices_of(so2.name)
	paid = frappe.get_doc("Sales Order", so2.name)
	owed = round(float(paid.rounded_total or paid.grand_total), 2)
	R.check(
		"kn the simulated payment books one Payment Entry (found through the automatic invoice) for the order amount, "
		"and the Payment Request is Paid",
		len(entries) == 1
		and entries[0].reference_no == pending.name
		and abs(entries[0].paid_amount - owed) < 0.005
		and abs(pending.grand_total - owed) < 0.005
		and frappe.db.get_value("Payment Request", pending.name, "status") == "Paid",
		(entries, owed, frappe.db.get_value("Payment Request", pending.name, "status")),
	)
	R.check(
		"kn ... and the payer is sent where Webshop Settings say (Payment Success Url Orders: the list of orders)",
		answer == "/orders",
		answer,
	)
	R.check(
		"kn ... and the automatic Sales Invoice of a cart order, paid by that entry; the booking stays Confirmed",
		len(invoices) == 1
		and abs(invoices[0].grand_total - paid.grand_total) < 0.005
		and invoices[0].outstanding_amount == 0
		and booking(booking2).status == "Confirmed",
		(invoices, booking(booking2).status),
	)
	after = _order_page(first, "orders", so2.name)
	R.check(
		"kn ... the order page offers no Pay any more",
		after.status == 200 and not _has_pay(after.text),
		after.status,
	)
	invoice_page = _order_page(first, "invoices", invoices[0].name) if invoices else None
	R.check(
		"kn ... nor does the paid invoice (nothing outstanding)",
		invoice_page is not None and invoice_page.status == 200 and not _has_pay(invoice_page.text),
		invoice_page and invoice_page.status,
	)
	repeat = _press(first, "Sales Order", so2.name, token)
	R.check(
		"kn a second POST for the paid order is refused: nothing is outstanding, no new request",
		repeat.status >= 400
		and "already created" in repeat.text
		and len([row for row in _requests(so2.name) if row.docstatus == 1]) == 1,
		(repeat.status, repeat.text[:160]),
	)

	# ---- a Sales Invoice made by the owner is paid the same way, and the order stops offering Pay ----------------
	from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

	_request3, so3 = _kn_order(USERS[0], 86)
	invoice = make_sales_invoice(so3.name)
	invoice.insert()
	invoice.submit()
	frappe.db.commit()
	order_page = _order_page(first, "orders", so3.name)
	invoice_page = _order_page(first, "invoices", invoice.name)
	form = _pay_form(invoice_page.text)
	R.check(
		"kn the invoiced Sales Order no longer offers Pay; its Sales Invoice offers it (whole outstanding amount)",
		order_page.status == 200
		and not _has_pay(order_page.text)
		and invoice_page.status == 200
		and form.get("dt") == "Sales Invoice"
		and form.get("dn") == invoice.name,
		(order_page.status, invoice_page.status, form),
	)
	pressed = _press(first, "Sales Invoice", invoice.name, form.get("csrf_token", ""))
	made = _requests(invoice.name)
	R.check(
		"kn ... the press on the invoice is a 302 with one Payment Request for its outstanding amount",
		pressed.status == 302
		and len(made) == 1
		and made[0].reference_doctype == "Sales Invoice"
		and abs(made[0].grand_total - float(invoice.outstanding_amount)) < 0.005
		and made[0].email_to == USERS[0],
		(pressed.status, made),
	)
