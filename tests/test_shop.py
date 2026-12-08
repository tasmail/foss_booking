"""The rental through the Webshop cart (no site): the picker contract of the product page (`qa_verify` of
`tasmail/erpnext-infra` checks it on the assembled site), the pure rules of `shop_logic`, the guards in `hooks.py` and
the cart templates. The flow itself runs on a site: `tests/integration/shop.py`."""

import ast
import csv
import json
import os
import re
from datetime import datetime
from types import SimpleNamespace

from strings import PACKAGE

from foss_booking import shop_logic as rules


def translator(language):
	"""The translation function of a language from its csv (English: the text itself), as Frappe's `_()` would give it."""
	if language == "en":
		return lambda text: text
	with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
		table = {row[0]: row[1] for row in csv.reader(handle) if len(row) > 1}
	return lambda text: table[text]


PLACES = {"en": "Kyiv", "uk": "Києвом", "ru": "Киеву"}
WORDS = rules.picker_words(translator("en"), "en", 8, 0, PLACES["en"])
CONFIG = {"lang": "en", "zone": "Europe/Kyiv", "max_hours": 0}
# the checks of `qa_verify` (`booking_shell.product`), restated: a currency sign or code next to a number is money
CURRENCY = r"(?:[₴$€£₽]|\b(?:UAH|USD|EUR|GBP|RUB)\b|грн|руб)"
MONEY = re.compile(rf"{CURRENCY}\s?\d|\d[\d\s.,\u00a0\u202f]*\s?{CURRENCY}")
TAG = re.compile(r"<[^>]+>")


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


def inner(body, attribute):
	"""The inner HTML of the first element whose start tag carries `attribute` (the same rule as `qa_verify`)."""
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


# --- the picker --------------------------------------------------------------------------------------------------


def picker(language, minimum=8, maximum=0):
	words = rules.picker_words(translator(language), language, minimum, maximum, PLACES[language])
	return rules.picker_html("CRANE-25", {**CONFIG, "lang": language, "max_hours": maximum}, words)


def test_the_picker_meets_the_page_contract_of_qa_verify_in_every_language():
	for language in ("en", "uk", "ru"):
		for maximum in (0, 744):
			html = picker(language, maximum=maximum)
			root = inner(html, "data-fb-rental-picker")
			assert root is not None
			quote = inner(root, "data-fb-quote")
			assert quote == ""  # empty as served: the quote is written only after a period is chosen
			assert not MONEY.search(TAG.sub(" ", root.replace(quote, "", 1))), language
			assert html.count("data-fb-rental-picker") == 1
			assert (
				"data-foss-rental" not in html and "product-price" not in html
			)  # no old widget, no price block of ours


def test_the_picker_without_price_tiers_has_no_tiers_block():
	html = picker("en")
	assert "tier" not in html.lower() and "per day" not in html.lower() and "per week" not in html.lower()
	assert html.index("fb-rent-title") < html.index(
		"fb-rent-limits"
	)  # where the block will go: between the two


def test_the_picker_has_two_date_buttons_two_time_lists_and_the_four_fields_of_the_shop_unchanged():
	html = picker("en")
	for name in ("start_date", "start_time", "end_date", "end_time"):
		assert f'<input type="hidden" name="{name}">' in html
	assert 'type="date"' not in html and "<noscript" not in html
	assert (
		html.count("data-fb-date ") == 2
		and html.count("data-fb-time ") == 2
		and html.count("data-fb-pop ") == 2
	)
	assert 'data-fb-when="start"' in html and 'data-fb-when="end"' in html
	assert html.startswith(rules.HIDE_ADD_TO_CART) and ".btn-add-to-cart{display:none" in html
	assert 'data-item-code="CRANE-25"' in html and "data-fb-add" in html and rules.ASSET in html
	assert (
		"<iframe" not in html and "<script>" not in html
	)  # built into the page; the only script is the file
	assert (
		'class="fb-shell fb-rental-picker fb-rent"' in html
	)  # the booking stylesheet scopes under .fb-shell


def test_the_picker_is_labelled_and_the_popups_are_dialogs_the_buttons_open():
	html = picker("en")
	for side in ("start", "end"):
		assert f'aria-controls="fb-{side}-pop"' in html and f'id="fb-{side}-pop" role="dialog"' in html
		assert f'<label class="fb-sr" for="fb-{side}-time">' in html and f'id="fb-{side}-time"' in html
	assert html.count('aria-haspopup="dialog" aria-expanded="false"') == 2
	assert "<legend>Rent from</legend>" in html and "<legend>Rent to</legend>" in html
	assert 'role="status" aria-live="polite" data-fb-live' in html and 'role="alert" hidden' in html
	assert "<h2" in html and html.count("<form") == 1


def test_the_limits_of_the_rental_are_said_in_the_language_of_the_page():
	assert "Minimum rental: 8 h." in picker("en") and "Maximum rental" not in picker("en")
	assert "Мінімальна оренда: 8 год" in picker("uk") and "Максимальна оренда" in picker("uk", maximum=744)
	assert "Минимальная аренда: 8" in picker("ru") and "31 " in picker("en", maximum=744)


def test_the_vat_note_stands_under_the_shop_price_only_when_the_shop_shows_a_price():
	for language, note in (
		("en", "Prices are shown without VAT."),
		("uk", "Ціни вказано без ПДВ."),
		("ru", "Цены указаны без НДС."),
	):
		words = rules.picker_words(translator(language), language, 8, 0, PLACES[language])
		on = rules.picker_html("CRANE-25", {**CONFIG, "lang": language}, words, price_shown=True)
		off = rules.picker_html("CRANE-25", {**CONFIG, "lang": language}, words)
		assert words["vat_note"] == note
		assert on.count("data-fb-vat-note") == 1 and f">{note}</p>" in on
		assert "vat-note" not in off and note not in off
		assert on.index("data-fb-vat-note") < on.index(
			"data-fb-rental-picker"
		)  # under the price, before the picker
		assert not MONEY.search(TAG.sub(" ", on))  # still no amount of money of ours
	# the product page asks for it where the template of Webshop shows its price: `show_price` and a price
	assert rules.price_shown({"show_price": 1}, {"price": {"formatted_price": "1"}})
	assert not rules.price_shown({"show_price": 0}, {"price": {"formatted_price": "1"}})
	assert not rules.price_shown({"show_price": 1}, {"price": {}})  # hidden for a guest, or no price list
	assert not rules.price_shown({"show_price": 1}, {}) and not rules.price_shown({"show_price": 1}, None)
	assert "shows_price = rules.price_shown(cart_settings, cart.get(" in read("shop.py")


def test_the_vat_note_is_escaped():
	words = {**WORDS, "vat_note": '<b onclick="x">&'}
	html = rules.picker_html("CRANE-25", CONFIG, words, price_shown=True)
	assert "&lt;b onclick=&quot;x&quot;&gt;&amp;</p>" in html and '<b onclick="x">' not in html


def test_the_zone_is_a_thin_line_in_the_page_language_and_only_the_script_shows_it():
	assert "data-fb-zone hidden></div>" in picker(
		"en"
	)  # hidden as served: the script shows it when the clocks differ
	for language, note in (("en", "Time in Kyiv"), ("uk", "Час за Києвом"), ("ru", "Время по Киеву")):
		html = picker(language)
		attribute = re.search(r'data-fb-words="([^"]*)"', html).group(1)
		words = json.loads(attribute.replace("&quot;", '"').replace("&amp;", "&").replace("&#x27;", "'"))
		assert words["zone_note"] == note
		assert "UTC" not in note and "+" not in note  # no offset
	assert "Kyiv" not in re.search(r'data-fb-words="([^"]*)"', picker("uk")).group(1)  # no English city on uk


def test_the_words_of_the_script_are_one_escaped_attribute_with_every_word_it_needs():
	html = picker("uk")
	attribute = re.search(r'data-fb-words="([^"]*)"', html).group(1)
	words = json.loads(attribute.replace("&quot;", '"').replace("&amp;", "&"))
	assert set(words) == set(rules.SCRIPT_WORDS)
	assert "{0}" in words["free"] and "{0}" in words["busy"] and words["free"] != words["busy"]
	assert all(words[key].strip() for key in words) and "Time" not in words["zone_note"]


def test_every_value_of_the_picker_is_escaped():
	words = {key: f'<b>"{key}"</b>' for key in WORDS}
	config = {"lang": 'x"><i>', "zone": '"><u>', "max_hours": 5}
	html = rules.picker_html('X"><script>alert(1)</script>', config, words)
	assert "<script>alert" not in html and "<b>" not in html and "<i>" not in html and "<u>" not in html
	assert "&lt;script&gt;" in html and "&quot;title&quot;" in html
	assert html.count("<script") == 1  # only the script file of the picker


def test_the_golden_picker_of_every_language():
	golden = PACKAGE.parent / "tests" / "golden" / "picker"
	for language in ("en", "uk", "ru"):
		path = golden / f"picker.{language}.html"
		html = picker(language, maximum=744)
		if os.environ.get("UPDATE_GOLDEN"):
			path.parent.mkdir(parents=True, exist_ok=True)
			path.write_text(html.replace("><", ">\n<") + "\n", encoding="utf-8")
		assert html.replace("><", ">\n<") + "\n" == path.read_text(encoding="utf-8"), language


# --- the pure rules ----------------------------------------------------------------------------------------------


def test_the_period_leads_the_line_description():
	period = rules.period_text("05.12.2026 09:00", "06.12.2026 18:00")
	assert period == "05.12.2026 09:00 – 06.12.2026 18:00"
	assert rules.period_text("", "x") == ""
	text = rules.with_period("<div>A crane</div>", "Rental period", period)
	assert text == "<p>Rental period: 05.12.2026 09:00 – 06.12.2026 18:00</p><div>A crane</div>"
	assert rules.with_period(None, "P", "a <b>") == "<p>P: a &lt;b&gt;</p>"


def test_the_rental_rows_are_those_whose_item_has_an_offer():
	rows = [{"item_code": "CRANE"}, {"item_code": "NUT"}, {"item_code": None}]
	assert rules.rental_rows(rows, {"CRANE": {}}) == [{"item_code": "CRANE"}]
	assert rules.rental_rows(rows, {}) == []


def test_a_request_is_valid_for_the_decision_time_in_whole_days_or_without_end():
	assert [rules.validity_days(hours) for hours in (1, 24, 25, 48, 49)] == [1, 1, 2, 2, 3]
	assert (
		rules.validity_days(0) is None
		and rules.validity_days(None) is None
		and rules.validity_days(-5) is None
	)


def test_a_hold_has_lapsed_when_it_is_no_longer_active_or_its_time_is_over():
	now = datetime(2026, 12, 5, 12, 0)
	active = ("Pending confirmation", "Pending payment", "Confirmed")
	assert not rules.hold_lapsed("Pending confirmation", datetime(2026, 12, 5, 12, 1), now, active)
	assert rules.hold_lapsed("Pending confirmation", now, now, active)
	assert not rules.hold_lapsed("Pending confirmation", None, now, active)  # no deadline (K16)
	assert rules.hold_lapsed("Expired", None, now, active) and rules.hold_lapsed(
		"Cancelled", None, now, active
	)


# --- hooks, guards, templates, script ----------------------------------------------------------------------------


def test_the_checkout_methods_of_webshop_are_guarded_by_whitelisted_functions():
	from foss_booking import hooks

	assert hooks.override_whitelisted_methods == {
		"webshop.webshop.shopping_cart.cart.place_order": "foss_booking.shop.place_order",
		"webshop.webshop.shopping_cart.cart.request_for_quotation": "foss_booking.shop.request_for_quotation",
	}
	tree = ast.parse(read("shop.py"))
	whitelisted = {
		node.name
		for node in tree.body
		if isinstance(node, ast.FunctionDef)
		and any("whitelist" in ast.unparse(decorator) for decorator in node.decorator_list)
	}
	assert {"place_order", "request_for_quotation", "quote", "add_to_cart"} <= whitelisted
	assert "allow_guest=True" in read("shop.py").split("def quote")[0].rsplit("@frappe", 1)[1]
	assert "allow_guest" not in read("shop.py").split("def add_to_cart")[0].rsplit("@frappe", 1)[1]


def test_the_shop_hooks_replace_the_old_widget():
	from foss_booking import hooks

	assert hooks.update_website_context == ["foss_booking.shop.product_page", "foss_booking.shop.order_page"]
	assert "foss_booking.install.check_cart_templates" in hooks.after_migrate
	assert "foss_booking.shop.clear_product_pages" in hooks.doc_events["Booking Offer"]["on_update"]
	quotation = hooks.doc_events["Quotation"]
	assert quotation["before_validate"][-1] == "foss_booking.shop.before_validate"
	assert quotation["on_submit"][-1] == "foss_booking.shop.on_submit"
	assert quotation["on_trash"][-1] == quotation["on_cancel"][-1] == "foss_booking.shop.release"
	assert quotation["on_update_after_submit"][-1] == "foss_booking.shop.after_submit_change"
	assert hooks.doc_events["Sales Order"]["on_submit"] == [
		"foss_booking.orders.on_submit",
		"foss_booking.shop.approved",
	]
	assert "foss_booking.shop.booking_changed" in hooks.doc_events["Booking"]["on_update"]
	for path in (
		"webshop.py",
		"public/js/rental_widget.js",
		"public/css/rental_widget.css",
		"public/css/rental_frame.css",
	):
		assert not (PACKAGE / path).exists()


def test_the_cart_templates_add_only_the_period_and_keep_webshops_own_markup():
	items = read("templates/includes/cart/cart_items.html")
	assert (
		items.count("{% include") == 1
		and '{% include "webshop/templates/includes/cart/cart_items.html" %}' in items
	)
	assert (
		"foss_booking_cart_line(d)" in items
		and "data-fb-period" in items
		and "data-fb-cart-template" in items
	)
	# the amount of the line stands in OUR row, whatever Webshop's "Show Price in Quotation" says (its own cell obeys it)
	# without VAT (`net_amount`; `amount` is gross when a tax is included in the rate), and only when there is an amount
	assert (
		'{% if d.net_amount %}: <span data-fb-amount>{{ d.get_formatted("net_amount") }}</span> {{ _("without VAT") }}{% endif %}'
		in items
	)
	assert 'get_formatted("amount")' not in items
	assert "cart_settings" not in items and "show_price" not in items
	assert (
		".number-spinner{visibility:hidden}" in items
	)  # no +/- on a rental line; Webshop's hidden-by-style qty stays
	assert ".item-rate{white-space:nowrap}" in items  # the narrow rate cell keeps "Rate: price" on one line
	assert "<td style=" not in items and "cart-item-image" not in items  # no copy of Webshop's row markup
	order = read("templates/includes/cart/place_order.html")
	assert "foss_booking_cart_has_rental(doc)" in order and "btn-request-for-quotation" in order
	assert '_("Send rental request")' in order and "btn-place-order" not in order and "card-body" not in order
	assert '{% include "webshop/templates/includes/cart/place_order.html" %}' in order


def test_the_picker_script_writes_answers_as_text_only():
	script = read("public/js/rental_picker.js")
	assert "innerHTML" not in script and "textContent" in script and "DOMParser" in script
	assert "foss_booking.shop.quote" in script and "foss_booking.shop.add_to_cart" in script
	assert "X-Frappe-CSRF-Token" in script and "/login?redirect-to=" in script
	# both POSTs (quote, add to cart) carry the page language: the server answers in it, not in the profile language
	assert script.count("_lang: cfg.lang") == 1 and "post(method, args)" in script


def test_the_product_page_names_the_zone_by_its_place_in_the_page_language_not_by_offset_or_city():
	source = read("shop.py")
	body = source[source.index("def product_page") : source.index("HIDE_PAY")]
	assert "wording.zone_place(_business_zone(), datetime.now(UTC), lang, after=True)" in body
	assert "zone_label" not in body and "rsplit" not in body  # no offset, no English city on uk and ru
	assert (
		"rules.picker_words(_, lang," in body
		and "rules.picker_html(doc.item_code, config, words, _tier_cards(doc.item_code), shows_price)" in body
	)


class Doc(dict):
	"""A document as the page context holds it: keys read as attributes, a missing key is None for `get`."""

	__getattr__ = dict.get

	def __setattr__(self, key, value):
		self[key] = value


def order_page(doctype, doc=None, parents=None, name="SAL-QTN-1"):
	"""`shop.order_page` run on its own source (the module needs a site), with `_` marking a translated label."""
	node = next(
		n
		for n in ast.parse(read("shop.py")).body
		if isinstance(n, ast.FunctionDef) and n.name == "order_page"
	)
	frappe = SimpleNamespace(
		form_dict={"doctype": doctype, "name": name} if doctype else {},
		db=SimpleNamespace(get_value=lambda *args: "Other"),  # not a shop cart: no Pay to hide
	)
	scope = {"frappe": frappe, "_": lambda text: f"uk:{text}", "CART": "Shopping Cart", "HIDE_PAY": ""}
	exec(compile(ast.Module([node], []), "shop.py", "exec"), scope)  # noqa: S102 - our own source
	context = Doc(doc=doc, parents=parents)
	scope["order_page"](context)
	return context


def test_a_quotation_page_has_a_customer_for_the_script_of_webshop():
	# Webshop's order.html prints `customer: '{{doc.customer}}'` into a script: a Quotation has no such field, and the
	# template engine puts a "no such element" message there that breaks the whole script
	assert order_page("Quotation", Doc(name="SAL-QTN-1")).doc.customer == ""
	assert order_page("Quotation", Doc(customer="Acme")).doc.customer == "Acme"
	assert order_page("Sales Order", Doc(name="SAL-ORD-1")).doc.get("customer") is None


def test_the_breadcrumbs_of_a_portal_page_are_translated_into_a_new_list():
	shared = [{"label": "Quotations", "route": "quotations"}]
	for doctype in ("Quotation", "Sales Order"):
		context = order_page(doctype, Doc(), shared)
		assert context.parents == [{"label": "uk:Quotations", "route": "quotations"}]
	assert shared == [{"label": "Quotations", "route": "quotations"}]  # the shared defaults are not changed
	assert order_page("Quotation", Doc()).parents == []
	assert order_page(None, Doc(), shared).parents is shared  # a page that is no document: untouched
	assert order_page("Quotation", Doc(), shared, name=None).parents is shared  # a list page: untouched


def test_a_breadcrumb_entry_without_a_label_is_left_as_it_is():
	# the list pages of Frappe and the pages of Webshop use `title` or `name`; a `label` is not guaranteed
	entries = [
		{"route": "me", "title": "My Account"},
		{"name": "Home", "route": "/"},
		{"label": "", "route": "x"},
		{"label": None, "route": "y"},
		"Home",
		None,
		{"label": "Orders", "route": "orders"},
	]
	context = order_page("Sales Order", Doc(), entries)
	assert context.parents == [*entries[:6], {"label": "uk:Orders", "route": "orders"}]
	assert entries[-1] == {"label": "Orders", "route": "orders"}


# --- the unit name of a rental product (master data in one language, translated where it is shown) -----------------


def csv_translator(language):
	"""Like Frappe's `_()`: a row with a context is the key `text:context`, a lookup with a context tries it first and
	then the plain text; no row: the text as it is."""
	with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
		rows = [row for row in csv.reader(handle) if len(row) > 1]
	table = {f"{row[0]}:{row[2]}" if len(row) == 3 and row[2] else row[0]: row[1] for row in rows}

	def translate(text, lang=None, context=None):
		return (context and table.get(f"{text}:{context}")) or table.get(text, text)

	return translate


def unit_page(language, uom="Hour", rental=True, info=True, zone=""):
	"""`shop.product_page` run on its own source up to the unit (the business zone is not set: it returns right after);
	returns the context the hook was given."""
	node = next(
		n
		for n in ast.parse(read("shop.py")).body
		if isinstance(n, ast.FunctionDef) and n.name == "product_page"
	)
	from foss_booking.rental import pricing

	scope = {
		"pricing": pricing,
		"_": csv_translator(language) if language != "en" else (lambda text, lang=None, context=None: text),
		"rental_offer": lambda code: SimpleNamespace(rental_max_hours=0) if rental else None,
		"_settings": lambda: SimpleNamespace(business_time_zone=zone),
	}
	exec(compile(ast.Module([node], []), "shop.py", "exec"), scope)  # noqa: S102 - our own source
	cart = {"cart_settings": {"enabled": 1}}
	if info:
		cart["product_info"] = {"uom": uom, "price": {}}
	context = Doc(doc=Doc(doctype="Website Item", item_code="CRANE"), shopping_cart=cart)
	scope["product_page"](context)
	return context


def shown_unit(context):
	return context.shopping_cart["product_info"]["uom"]


def test_the_unit_of_a_rental_product_page_is_translated_in_the_product_info():
	assert unit_page("uk").shopping_cart["product_info"] == {"uom": "Година", "price": {}}
	assert shown_unit(unit_page("ru")) == "Час"
	assert shown_unit(unit_page("en")) == "Hour"


def test_the_unit_is_translated_also_when_the_business_zone_is_not_set():
	assert shown_unit(unit_page("uk", zone="")) == "Година"


def test_a_unit_other_than_the_stock_hour_is_shown_as_stored():
	assert shown_unit(unit_page("uk", uom="Година")) == "Година"  # an old demo, a site with its own unit
	assert shown_unit(unit_page("ru", uom="Час")) == "Час"
	assert shown_unit(unit_page("ru", uom="Box")) == "Box"
	assert shown_unit(unit_page("ru", uom="Hours")) == "Hours"


def test_a_product_that_is_not_a_rental_keeps_its_unit_and_a_page_without_info_is_left_alone():
	assert shown_unit(unit_page("uk", rental=False)) == "Hour"
	assert "product_info" not in unit_page("uk", info=False).shopping_cart
	assert shown_unit(unit_page("uk", uom=None)) is None


def test_hour_has_one_row_in_uk_and_ru_with_the_context_of_the_rental_unit():
	for language, word in (("uk", "Година"), ("ru", "Час")):
		with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
			rows = [row for row in csv.reader(handle) if row and row[0] == "Hour"]
		assert rows == [["Hour", word, "Rental unit"]], language


def test_a_plain_hour_is_not_translated_by_our_files_so_erpnexts_setup_wizard_is_unaffected():
	# the wizard makes the stock units with `_(name)`: a row without a context would make "Година" instead of "Hour"
	for language in ("uk", "ru"):
		_ = csv_translator(language)
		assert _("Hour") == "Hour" and _("Hour", context="Other") == "Hour", language
		assert _("Hour", context="Rental unit") != "Hour", language


def render_cart_row(uom, language="uk"):
	"""The rental row of `cart_items.html` with Webshop's own rows left out, `_` the csv of the language."""
	from jinja2 import DictLoader, Environment, select_autoescape

	loader = DictLoader(
		{
			"webshop/templates/includes/cart/cart_items.html": "",
			"cart": read("templates/includes/cart/cart_items.html"),
		}
	)
	line = Doc(name="row-1", item_name="Crane", uom=uom, net_amount=0)
	line.get_formatted = lambda key: "3.00"
	return (
		Environment(loader=loader, autoescape=select_autoescape(["html"]))
		.get_template("cart")
		.render(
			doc=SimpleNamespace(items=[line]),
			foss_booking_cart_line=lambda row: SimpleNamespace(period="1 Jan", lapsed=False),
			_=csv_translator(language),
		)
	)


def test_the_rental_row_of_the_cart_shows_the_unit_translated():
	assert "(3.00 Година)" in render_cart_row("Hour")
	assert "(3.00 Час)" in render_cart_row("Hour", "ru")
	assert "(3.00 Година)" in render_cart_row("Година")  # data made before the change: shown as stored
	assert "(3.00 Година)" not in render_cart_row("Час")  # only the stock Hour is translated


def test_the_rental_row_of_the_cart_escapes_the_unit_and_has_none_without_it():
	assert "(3.00 &lt;b&gt;)" in render_cart_row("<b>")
	assert "(3.00 )" in render_cart_row(None)
