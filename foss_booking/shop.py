"""Rental through the Webshop cart, sent as a request (plan D1 - D5, owner decisions K2, K4, K8, K10, K13, K16).

- The product page of a published rental Item (`update_website_context`): a period picker in place of "Add to Cart"
  (`shop_logic.picker_html`, script `public/js/rental_picker.js`). `quote` tells the hours and the shop's price for a
  period, `add_to_cart` holds the period ("Pending confirmation" until `hold_minutes_unpaid` is over, K8) and puts it
  on a cart line (the period, the Booking, the unit). One line per Item: a second period replaces the line and its hold
  (K13). The shop cart needs a logged-in customer (K4); the guest is sent to the login and back.
- The cart is the Webshop Quotation ("Shopping Cart"). A rental line without a period (the grid, list or wishlist
  "Add to Cart") is refused; the quantity of a rental line is its billable hours; a removed line, an emptied or
  deleted cart releases its holds.
- Checkout: `place_order` and `request_for_quotation` of Webshop are guarded (`override_whitelisted_methods`). A cart
  with a rental line is never ordered directly; "Send rental request" submits it as a Quotation (also when Webshop
  saves quotations as drafts), holding again a line whose hold ran out. The whole cart, plain lines too, is ONE request
  (K10). The holds then wait for the owner until `owner_decision_hours` (0: no deadline, K16); the customer and the owner
  are mailed. The owner approves with "Create > Sales Order" + Submit (`orders.py` confirms) and declines with "Set as
  Lost"; the customer cancels a waiting request from the manage link of the mail (the request is set Lost,
  "Cancelled by customer"). A request that expired cannot be approved any more (the customer was told).

Online payment is not here: it is the standard Webshop order page after approval (K3, see AGENTS.md).
Needs a site: covered by `tests/integration/shop.py`; the pure rules are in `shop_logic.py`.
"""

from contextlib import nullcontext
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import add_days, flt, fmt_money, formatdate, nowdate, strip_html

from foss_booking import orders
from foss_booking import shop_logic as rules
from foss_booking.booking_core import hold, logic
from foss_booking.booking_core import service as core
from foss_booking.booking_core.errors import BookingError, Busy, SlotTaken
from foss_booking.booking_core.loader import load_context
from foss_booking.engine import rental
from foss_booking.engine.tokens import issue_token
from foss_booking.engine.tz import UTC, load_zone
from foss_booking.rules import LANGUAGES
from foss_booking.utils import rule_errors

CART = "Shopping Cart"
MSG_LOGIN = "Log in to send a rental request."


# --- helpers -----------------------------------------------------------------------------------------------------


def _webshop_cart():
	from webshop.webshop.shopping_cart import cart

	return cart


def _as_system(cart):
	"""Webshop's own way to write the cart as the system (`system_permissions`), when this Webshop has it."""
	return getattr(cart, "system_permissions", nullcontext)()


def _is_cart(doc):
	return doc.doctype == "Quotation" and doc.get("order_type") == CART


def _settings():
	return frappe.get_cached_doc("Booking Settings")


def rental_offer(item_code):
	"""The published rental Offer of an Item while the booking is on, else None: only those are rented in the shop."""
	if not item_code or not _settings().enabled:
		return None
	entry = orders.item_offers().get(item_code)
	if not entry:
		return None
	offer = frappe.get_cached_doc("Booking Offer", entry["offer"])
	return offer if offer.is_published and offer.booking_mode == "Rental" else None


def _rental_rows(doc):
	return rules.rental_rows(doc.get("items"), orders.item_offers())


def _business_zone():
	return load_zone(_settings().business_time_zone)


def _shown(instant):
	"""An aware instant as the customer reads it: the date in the site's format and the time, in the business zone
	(the zone of the picker)."""
	local = instant.astimezone(_business_zone())
	return f"{formatdate(local.date())} {local:%H:%M}"


def _period(row):
	"""The period text of a cart line, from its Datetime fields (system zone)."""
	return rules.period_text(_shown(orders._aware(row.rental_start)), _shown(orders._aware(row.rental_end)))


def _interval(offer, params):
	"""The aware `(start, end)` of the four picker fields, by the rules of the public rental page (step grid, the
	clocks, the past, the horizon, the longest rental); a refusal is a translated validation message."""
	from foss_booking.pages import service

	_values, error, instants = service.rental_interval(offer, params)
	if error or not instants:
		frappe.throw(error or _(service.MSG_PICK), title=_("Rental period"))
	return instants[0].astimezone(UTC), instants[1].astimezone(UTC)


def _active(doc):
	"""The active Bookings that the cart or request holds and no Sales Order took over yet."""
	if doc.is_new():
		return []
	return frappe.get_all(
		"Booking",
		filters={
			"quotation": doc.name,
			"sales_order": ["is", "not set"],
			"status": ["in", list(logic.ACTIVE)],
		},
		pluck="name",
	)


def _booker(quotation):
	"""The customer's values on the Booking: the mails of the request go to the address of the shop account."""
	email = quotation.get("contact_email") or frappe.session.user
	values = {
		"booker_language": frappe.local.lang if frappe.local.lang in LANGUAGES else None,
		"booker_time_zone": _settings().business_time_zone,
		"customer": quotation.party_name if quotation.quotation_to == "Customer" else None,
	}
	if "@" in (email or ""):  # an account without an address (Administrator) gets no mail
		values["booker_email_hash"] = logic.email_hash(email, core._salt())
		values["booker_email"] = logic.normalise_email(email)
	return values


def _hold(offer, start, end, quotation):
	"""Hold `[start, end)` for the customer by the public rules (working hours, notice, horizon, the open requests of
	the product) on the first free unit, in the caller's transaction; the hold ends after `hold_minutes_unpaid` (K8).
	Returns the Booking, or None when no unit is free."""
	now = datetime.now(UTC)
	db_now = logic.to_db(now)
	settings = _settings()
	with rule_errors():
		core._check_span(offer.name, start, end, now)
		ctx = load_context(offer.name, logic.to_db(start), logic.to_db(end), db_now)
		core._rental_minutes(ctx, start, end)
		core._check_product_requests(ctx.event, settings, db_now)
	units = rental.free_units(ctx.rules, ctx.resources, now, start, end, ctx.zone) if ctx.resources else []
	expires = db_now + timedelta(minutes=settings.hold_minutes_unpaid or 15)
	for unit in units:
		try:
			return hold.hold_in_tx(
				offer.name,
				start,
				end,
				resource=unit,
				name=quotation.get("customer_name") or quotation.get("party_name") or "",
				expires=expires,
				extra=_booker(quotation),
				now=now,
			)
		except (SlotTaken, Busy):
			continue  # taken meanwhile, or being taken by a save not yet committed: the next unit
		except BookingError as error:
			with rule_errors():
				raise error from None
	return None


def _link(booking, quotation, row):
	frappe.db.set_value(
		"Booking", booking, {"quotation": quotation.name, "quotation_item": row.name}, update_modified=False
	)


def _mail(names, stage=None, kind=None, tokens=None):
	"""After the commit: the mails of a stage (`send.notify`) or of one kind, for each Booking. Never raises."""
	from foss_booking.notify import send

	if frappe.flags.get("foss_booking_no_mail"):
		return
	for name in names:
		if stage:
			send.notify(name, stage, (tokens or {}).get(name), rental=True)
			continue
		try:
			send.send_for(name, kind)
			frappe.db.commit()
		except Exception:  # noqa: BLE001 - a mail must never break the request
			send._failed(name, kind)


def _after_commit(function):
	frappe.db.after_commit.add(function)


# --- the product page --------------------------------------------------------------------------------------------


def product_page(context):
	"""`update_website_context`: the period picker on the page of a Website Item whose Item has a published rental
	Offer, while the shop cart is on. It is put first in the description, right under the shop's price where "Add to
	Cart" was; every other page is left as it is."""
	doc = context.get("doc")
	if not doc or getattr(doc, "doctype", None) != "Website Item":
		return
	cart_settings = (context.get("shopping_cart") or {}).get("cart_settings")
	if not cart_settings or not cart_settings.get("enabled"):
		return
	offer = rental_offer(doc.get("item_code"))
	if not offer or not _settings().business_time_zone:
		return
	own = doc.get("web_long_description") or ""
	if "data-fb-rental-picker" in own:
		return  # the hook ran twice on this document
	from foss_booking.notify import wording
	from foss_booking.pages import logic as page_logic

	words = {
		# the offset only: the zone's city is an English word (`wording.zone_label` gives "Kyiv, UTC+2")
		"help": _("Times are local ({0}). Choose the start and the end.").format(
			wording.zone_label(_business_zone(), datetime.now(UTC)).rsplit(", ", 1)[-1]
		),
		"start": _("Start"),
		"end": _("End"),
		"date": _("Date"),
		"time": _("Time"),
		"button": _("Add the period to the cart"),
		"failed": _("Something went wrong. Please try again."),
	}
	picker = rules.picker_html(doc.item_code, page_logic.time_options(offer.slot_step_minutes), words)
	# Webshop prints `_(web_long_description)`: with the picker in front, that string would match no Translation, so the
	# text is translated here (the same lookup, in the language of the request) and the picker is put in front of it
	text = own if strip_html(own).strip() else (doc.get("description") or "")
	doc.web_long_description = picker + (_(text) if text else "")


HIDE_PAY = "<style>#pay-for-order{display:none !important}</style>"


def order_page(context):
	"""`update_website_context` of the portal page of a Quotation (`/quotations/<name>`): a shop rental request shows no
	"Pay" button (Webshop shows it while checkout is on, and ERPNext refuses a payment against a Quotation; payment
	comes after approval, on the Sales Order). The hook runs before the page's own context (which sets
	`enabled_checkout`), so the button is hidden by a style in the head."""
	form = frappe.form_dict or {}
	if form.get("doctype") != "Quotation" or not form.get("name"):
		return
	found = frappe.db.get_value("Quotation", form.get("name"), "order_type")
	if found != CART or not frappe.get_all(
		"Quotation Item",
		filters={"parent": form.get("name"), "item_code": ["in", list(orders.item_offers()) or [""]]},
		limit=1,
	):
		return
	context.head_include = (context.get("head_include") or "") + HIDE_PAY


def clear_product_pages(doc=None, method=None):
	"""A Booking Offer was saved or deleted: the cached product pages are made again (they hold the picker)."""
	from frappe.website.utils import clear_website_cache

	clear_website_cache()


def _shop_price(item_code, hours):
	"""`(rate, currency)` of one unit of the Item at `hours` units for this visitor, or None when the shop shows no
	price. The rate is what the cart line will get: ERPNext's `get_item_details` for a cart Quotation (the visitor's
	price list, the pricing rules of a Quotation), the same function that prices the line when the cart is saved."""
	shop = frappe.get_cached_doc("Webshop Settings")
	guest = frappe.session.user == "Guest"
	if not shop.show_price or (guest and shop.hide_price_for_guest):
		return None
	from erpnext.stock.get_item_details import get_item_details

	cart = _webshop_cart()
	party = None if guest else cart.get_party()
	price_list = shop.price_list if guest else cart._set_price_list(shop, None)
	currency = frappe.db.get_value("Price List", price_list, "currency") if price_list else None
	if not currency:
		return None
	args = {
		"item_code": item_code,
		"qty": hours,
		"doctype": "Quotation",
		"order_type": CART,
		"company": shop.company,
		"selling_price_list": price_list,
		"price_list_currency": currency,
		"currency": currency,
		"conversion_rate": 1,
		"plc_conversion_rate": 1,
		"transaction_date": nowdate(),
		"customer": party.name if party and party.doctype == "Customer" else None,
		"customer_group": shop.default_customer_group if guest else None,
		"quotation_to": "Customer",
		"party_name": party.name if party else None,
	}
	with _as_system(cart):
		found = get_item_details(args)
	price = flt(found.get("price_list_rate"))
	margin = flt(found.get("margin_rate_or_amount"))
	if margin:  # a margin rule raises the list rate first, as on the line
		price += price * margin / 100 if found.get("margin_type") == "Percentage" else margin
	if flt(found.get("discount_percentage")):  # as ERPNext prices the line: a percentage, else an amount
		rate = price * (1 - flt(found.get("discount_percentage")) / 100)
	else:
		rate = price - flt(found.get("discount_amount"))
	return (rate, currency) if rate and rate > 0 else None


@frappe.whitelist(allow_guest=True, methods=["POST"])
def quote(item_code, start_date=None, start_time=None, end_date=None, end_time=None):
	"""What a period of a rental product would be: `{"lines", "free"}` (the time, the billed hours at the shop's price,
	whether a unit is free). Reads only; counted per client address like the quote of the public rental page."""
	from foss_booking.pages import logic as page_logic
	from foss_booking.pages import service

	offer = rental_offer(item_code)
	if not offer:
		frappe.throw(_(rules.MSG_NOT_RENTABLE))
	if not service.hit("quote"):
		raise frappe.RateLimitExceededError(_("Too many attempts. Please try again later."))
	start, end = _interval(
		offer,
		{"start_date": start_date, "start_time": start_time, "end_date": end_date, "end_time": end_time},
	)
	with rule_errors():
		found = core.rental_quote(offer.name, start, end)
	lang = frappe.local.lang if frappe.local.lang in LANGUAGES else "en"
	hours = orders._quantity(offer, found["minutes"])
	lines = [_("Rental time: {0}").format(page_logic.duration_text(found["minutes"], lang))]
	price = _shop_price(item_code, hours)
	if price:
		lines.append(
			_("Billed: {0} h at {1} per hour = {2}").format(
				hours, fmt_money(price[0], currency=price[1]), fmt_money(price[0] * hours, currency=price[1])
			)
		)
	lines.append(
		_("A started hour is billed as a whole hour. The minimum is {0} h.").format(
			offer.rental_min_hours or 1
		)
	)
	several = len(offer.resources) > 1
	if found["free"]:
		lines.append(
			_("A machine is free at this time.") if several else _("The machine is free at this time.")
		)
	else:
		lines.append(
			_("No machine is free at this time. Please choose another time.")
			if several
			else _("The machine is not free at this time. Please choose another time.")
		)
	return {"lines": lines, "free": found["free"]}


@frappe.whitelist(methods=["POST"])
def add_to_cart(item_code, start_date=None, start_time=None, end_date=None, end_time=None):
	"""Hold the period and put it on the customer's cart: one line per Item, a second period replaces the line and its
	hold in the same transaction (K13). A taken period is HTTP 409 with a neutral message."""
	if frappe.session.user == "Guest":
		frappe.throw(_(MSG_LOGIN), frappe.PermissionError)
	offer = rental_offer(item_code)
	if not offer:
		frappe.throw(_(rules.MSG_NOT_RENTABLE))
	start, end = _interval(
		offer,
		{"start_date": start_date, "start_time": start_time, "end_date": end_date, "end_time": end_time},
	)
	cart = _webshop_cart()
	quotation = cart._get_cart_quotation()
	for row in quotation.get("items", {"item_code": item_code}):
		if row.get("booking"):
			hold.release_in_tx(row.booking, "replaced in the cart")
	quotation.set("items", [row for row in quotation.get("items") if row.item_code != item_code])
	booking = _hold(offer, start, end, quotation)
	if not booking:
		frappe.throw(_(rules.MSG_PERIOD_NOT_AVAILABLE), orders.PeriodTaken, title=_("Period not available"))
	zone = orders._system_zone()
	row = quotation.append(
		"items",
		{
			"doctype": "Quotation Item",
			"item_code": item_code,
			"qty": booking.rental_billable_hours or 1,
			"rental_start": start.astimezone(zone).replace(tzinfo=None),
			"rental_end": end.astimezone(zone).replace(tzinfo=None),
			"booking": booking.name,
			"booking_resource": booking.resource,
			"description": rules.with_period(
				frappe.db.get_value("Item", item_code, "description"),
				_("Rental period"),
				rules.period_text(_shown(start), _shown(end)),
			),
			"warehouse": frappe.get_cached_value(
				"Website Item", {"item_code": item_code}, "website_warehouse"
			),
		},
	)
	cart.apply_cart_settings(quotation=quotation)
	quotation.flags.ignore_permissions = True
	quotation.payment_schedule = []
	with _as_system(cart):
		quotation.save()
	_link(booking.name, quotation, row)
	cart.set_cart_count(quotation)
	return {"quotation": quotation.name}


# --- checkout: the guards of Webshop's whitelisted methods -------------------------------------------------------


def has_rental(quotation):
	return bool(_rental_rows(quotation))


@frappe.whitelist()
def place_order():
	"""Guard of `webshop.webshop.shopping_cart.cart.place_order`: a cart with a rental line is never ordered directly
	(that would confirm the period with no owner approval); any other cart is Webshop's own checkout."""
	cart = _webshop_cart()
	if has_rental(cart._get_cart_quotation()):
		frappe.throw(_(rules.MSG_DIRECT_ORDER), frappe.PermissionError)
	return cart.place_order()


@frappe.whitelist()
def request_for_quotation():
	"""Guard of `webshop.webshop.shopping_cart.cart.request_for_quotation`: a cart with a rental line becomes the
	rental request (`send_request`); any other cart is Webshop's own request."""
	cart = _webshop_cart()
	quotation = cart._get_cart_quotation()
	if not has_rental(quotation):
		return cart.request_for_quotation()
	return send_request(quotation)


def send_request(quotation):
	"""Submit the cart as the rental request, ALWAYS (also with `save_quotations_as_draft`: a draft would still be
	the cart). A line whose hold ran out is held again by the public rules, or the request is refused (HTTP 409).
	The request is valid for the owner's decision time in whole days (none when there is no deadline, K16)."""
	now = logic.to_db(datetime.now(UTC))
	for row in _rental_rows(quotation):
		current = row.get("booking") and frappe.db.get_value(
			"Booking", row.booking, ["status", "hold_expires_at"], as_dict=True
		)
		if current and not rules.hold_lapsed(current.status, current.hold_expires_at, now, logic.ACTIVE):
			continue
		offer = rental_offer(row.item_code)
		booking = None
		if offer:
			if row.get("booking"):
				hold.release_in_tx(row.booking, "hold ran out")
			start, end, _minutes = orders._period(quotation, row, offer)
			booking = _hold(offer, start, end, quotation)
		if not booking:
			frappe.throw(
				_(rules.MSG_PERIOD_GONE).format(row=row.idx, item=row.item_name or row.item_code),
				orders.PeriodTaken,
				title=_("Period not available"),
			)
		row.booking, row.booking_resource = booking.name, booking.resource
		_link(booking.name, quotation, row)
	days = rules.validity_days(core._decision_hours(_settings()))
	quotation.valid_till = add_days(nowdate(), days) if days else None
	quotation.flags.ignore_permissions = True
	with _as_system(_webshop_cart()):
		quotation.submit()
	return quotation.name


# --- document events of the cart Quotation ----------------------------------------------------------------------


def before_validate(doc, method=None):
	"""A rental line of the cart must come from the product page (a period and its Booking): the grid, list and
	wishlist "Add to Cart" are refused; its quantity is the billable hours of its period (the cart's +/- cannot change
	it)."""
	if not _is_cart(doc):
		return
	offers = orders.item_offers()
	for row in doc.get("items"):
		if row.item_code not in offers:
			row.is_bookable = 0
			continue
		offer = orders._offer(offers, row)
		# a line without a period (grid, list, wishlist): "choose the period on the product page"
		_start, _end, minutes = orders._period(doc, row, offer)
		row.is_bookable, row.qty = 1, orders._quantity(offer, minutes)


def before_save(doc, method=None):
	"""A line removed from the cart (or replaced) releases its hold."""
	if not _is_cart(doc) or doc.docstatus != 0:
		return
	kept = {row.get("booking") for row in doc.get("items")}
	for name in _active(doc):
		if name not in kept:
			hold.release_in_tx(name, "removed from the cart")


def on_submit(doc, method=None):
	"""The cart became the request: its holds wait for the owner until the decision deadline (none when
	`owner_decision_hours` is 0, K16); the customer gets "request received" with a manage link (new token) and the
	owner "new rental request". Only a Webshop cart: a Desk quotation never mails."""
	if not _is_cart(doc):
		return
	names = [row.booking for row in _rental_rows(doc) if row.get("booking")]
	if not names:
		return
	now = datetime.now(UTC)
	deadline = logic.owner_deadline(now, core._decision_hours(_settings()))
	tokens = {}
	for name in names:
		issued = issue_token()
		frappe.db.set_value(
			"Booking",
			name,
			{
				"owner_pending_since": logic.to_db(now),
				"hold_expires_at": logic.to_db(deadline) if deadline else None,
				"token_hash": issued.token_hash,
			},
			update_modified=False,
		)
		tokens[name] = issued.token
	_after_commit(lambda: _mail(names, stage="waiting", tokens=tokens))


def after_submit_change(doc, method=None):
	""" "Set as Lost" of a request: its holds are released; the customer is told it is declined, unless the customer
	cancelled it."""
	if not _is_cart(doc) or doc.status != "Lost":
		return
	customer = doc.flags.get("foss_booking_customer_cancel")
	released = [
		name
		for name in _active(doc)
		if hold.release_in_tx(name, "cancelled by the customer" if customer else "request declined")
	]
	if released and not customer:
		_after_commit(lambda: _mail(released, kind="rental_declined"))


def release(doc, method=None):
	"""`on_cancel` and `on_trash` of a cart or request: the holds are released; a deleted cart (Webshop deletes an
	emptied one) clears the links first, so that Frappe's link check does not stop the delete."""
	if not _is_cart(doc):
		return
	for name in _active(doc):
		hold.release_in_tx(name, "request cancelled" if method == "on_cancel" else "cart emptied")
	if method == "on_trash":
		for name in frappe.get_all("Booking", filters={"quotation": doc.name}, pluck="name"):
			frappe.db.set_value(
				"Booking", name, {"quotation": None, "quotation_item": None}, update_modified=False
			)


# --- the Sales Order of an approved request ----------------------------------------------------------------------


def _expired_request(row):
	"""Whether the line comes from a shop request whose period expired while it waited (the customer was told)."""
	if not row.get("quotation_item"):
		return False
	rows = frappe.get_all(
		"Booking",
		filters={"quotation_item": row.quotation_item, "booker_email": ["is", "set"]},
		fields=["status"],
	)
	return bool(rows) and all(found.status == logic.EXPIRED for found in rows)


def check_request_alive(doc, method=None):
	"""`before_validate` of a Sales Order: a line of a shop request that expired is refused (the owner's time to
	decide is over and the customer was told; approving after the deadline is refused, as before)."""
	if doc.doctype != "Sales Order" or doc.docstatus != 0:
		return
	offers = orders.item_offers()
	for row in doc.get("items"):
		if row.item_code in offers and _expired_request(row):
			frappe.throw(_(rules.MSG_REQUEST_EXPIRED).format(row=row.idx), title=_("Request expired"))


def approved(doc, method=None):
	"""`on_submit` of a Sales Order (after `orders.on_submit` confirmed its Bookings): the customer of a shop request
	gets the confirmation."""
	if doc.doctype != "Sales Order":
		return
	names = []
	for row in _rental_rows(doc):
		found = row.get("booking") and frappe.db.get_value(
			"Booking", row.booking, ["booker_email", "status"], as_dict=True
		)
		if found and found.booker_email and found.status == logic.CONFIRMED:
			names.append(row.booking)
	if names:
		_after_commit(lambda: _mail(names, kind="confirmation"))


# --- the customer cancels a waiting request ----------------------------------------------------------------------


def _lost_reason():
	"""The seeded Quotation Lost Reason of a customer's cancellation (`orders.LOST_REASONS`), if it still exists."""
	language = frappe.db.get_single_value("System Settings", "language") or "en"
	text = orders.LOST_REASONS[1]
	for name in (text, _(text, lang=language)):
		if frappe.db.exists("Quotation Lost Reason", name):
			return name
	return None


def booking_changed(doc, method=None):
	"""`on_update` of a Booking: the customer cancelled a Booking of a waiting shop request from the manage link of the
	mail (after the token check of the page): the whole request is set Lost "Cancelled by customer" (D8). A portal user
	may not declare a quotation lost, so this runs as the system."""
	if doc.status != logic.CANCELLED or doc.get("cancelled_by") != "Booker" or not doc.get("quotation"):
		return
	if not doc.has_value_changed("status"):
		return
	found = frappe.db.get_value(
		"Quotation", doc.quotation, ["order_type", "docstatus", "status"], as_dict=True
	)
	if (
		not found
		or found.order_type != CART
		or found.docstatus != 1
		or found.status not in ("Open", "Replied")
	):
		return
	quotation = frappe.get_doc("Quotation", doc.quotation)
	quotation.flags.ignore_permissions = True
	quotation.flags.foss_booking_customer_cancel = True
	reason = _lost_reason()
	with _as_system(_webshop_cart()):
		quotation.declare_enquiry_lost(
			[{"lost_reason": reason}] if reason else [], [], detailed_reason=orders.LOST_REASONS[1]
		)


# --- the cart page -----------------------------------------------------------------------------------------------


def foss_booking_cart_line(row):
	"""For `templates/includes/cart/cart_items.html` (Jinja): `{"period", "lapsed"}` of a rental line, else None."""
	if not row.get("rental_start") or not row.get("rental_end"):
		return None
	lapsed = False
	if row.get("booking"):
		status, expires = frappe.db.get_value("Booking", row.booking, ["status", "hold_expires_at"]) or (
			None,
			None,
		)
		lapsed = rules.hold_lapsed(status, expires, logic.to_db(datetime.now(UTC)), logic.ACTIVE)
	return {"period": _period(row), "lapsed": lapsed}


def foss_booking_cart_has_rental(doc):
	"""For `templates/includes/cart/place_order.html` (Jinja): whether the cart has a rental line."""
	return bool(doc) and has_rental(doc)
