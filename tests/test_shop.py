"""The rental through the Webshop cart (no site): the picker contract of the product page (`qa_verify` of
`tasmail/erpnext-infra` checks it on the assembled site), the pure rules of `shop_logic`, the guards in `hooks.py` and
the cart templates. The flow itself runs on a site: `tests/integration/shop.py`."""

import ast
import re
from datetime import datetime

from strings import PACKAGE

from foss_booking import shop_logic as rules

WORDS = {
	"help": "Times are in Kyiv, UTC+2. Choose the start and the end.",
	"start": "Start",
	"end": "End",
	"date": "Date",
	"time": "Time",
	"button": "Add the period to the cart",
	"failed": "Something went wrong. Please try again.",
}
# the checks of `qa_verify` (`booking_shell.product`), restated: a currency sign or code next to a number is money
MONEY = re.compile(
	r"(?:[$€£₴₽]|\b(?:UAH|USD|EUR|RUB)\b)\s?\d|\d[\d\s.,  ]*\s?(?:[$€£₴₽]|\b(?:UAH|USD|EUR|RUB)\b)"
)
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


def test_the_picker_meets_the_page_contract_of_qa_verify():
	html = rules.picker_html("CRANE-25", ["08:00", "09:00"], WORDS)
	picker = inner(html, "data-fb-rental-picker")
	assert picker is not None
	quote = inner(picker, "data-fb-quote")
	assert quote == ""  # empty as served: the quote is written only after a period is chosen
	assert not MONEY.search(TAG.sub(" ", picker.replace(quote, "", 1)))
	assert (
		"data-foss-rental" not in html and "product-price" not in html
	)  # no old widget, no price block of ours


def test_the_picker_has_start_and_end_with_date_and_time_on_the_grid_and_hides_add_to_cart():
	html = rules.picker_html("CRANE-25", ["08:00", "08:30"], WORDS)
	for name in ("start_date", "start_time", "end_date", "end_time"):
		assert f'name="{name}"' in html
	assert html.count('type="date"') == 2 and html.count('<option value="08:30">08:30</option>') == 2
	assert html.startswith(rules.HIDE_ADD_TO_CART) and ".btn-add-to-cart{display:none" in html
	assert 'data-item-code="CRANE-25"' in html and "data-fb-add" in html and rules.ASSET in html
	assert "<iframe" not in html  # built into the page, no frame


def test_every_value_of_the_picker_is_escaped():
	words = {key: f'<b>"{key}"</b>' for key in WORDS}
	html = rules.picker_html('X"><script>alert(1)</script>', ['"><i>'], words)
	assert "<script>alert" not in html and "<b>" not in html and '"><i>' not in html
	assert "&lt;script&gt;" in html and "&quot;help&quot;" in html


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
	assert (
		".number-spinner{visibility:hidden}" in items
	)  # no +/- on a rental line; Webshop's hidden-by-style qty stays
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
