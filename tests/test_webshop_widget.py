"""The rental widget on the Webshop product page (no site): the marker, who gets it, and the selectors of the script."""

import re
import types

from strings import PACKAGE

from foss_booking import webshop


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


def test_the_marker_holds_only_the_address_of_the_form_a_title_and_a_visible_link(frappe):
	html = webshop.marker("tower-crane", "book", "uk")
	assert 'data-frame="/book/embed/tower-crane?lang=uk"' in html
	assert 'href="/book/tower-crane?lang=uk"' in html and 'class="foss-rental-link"' in html
	assert (
		"/assets/foss_booking/js/rental_widget.js" in html
		and "/assets/foss_booking/css/rental_widget.css" in html
	)
	assert "data-foss-rental" in html
	assert "lang=en" in webshop.marker("tower-crane", "book", "xx")  # an unknown language falls back


def test_every_value_in_the_marker_is_escaped(frappe):
	html = webshop.marker("a", 'bo"ok', "en")
	assert 'bo"ok' not in html and "bo&quot;ok" in html


def test_only_a_website_item_of_a_published_rental_gets_the_marker(frappe, monkeypatch):
	import sys

	service = types.SimpleNamespace(is_enabled=lambda: True, route=lambda: "book")
	monkeypatch.setitem(sys.modules, "foss_booking.pages.service", service)
	monkeypatch.setattr(webshop, "rental_slug", lambda code: "crane" if code == "CRANE" else None)
	frappe.local.lang = "en"
	item = types.SimpleNamespace(
		doctype="Website Item",
		website_content="<p>Own</p>",
		get=lambda k, d=None: {"item_code": "CRANE", "website_content": "<p>Own</p>"}.get(k, d),
	)
	webshop.mark_rental_item({"doc": item})
	assert item.website_content.startswith("<p>Own</p>") and "data-foss-rental" in item.website_content
	ordinary = types.SimpleNamespace(
		doctype="Website Item",
		website_content="<p>Own</p>",
		get=lambda k, d=None: {"item_code": "CHAIR", "website_content": "<p>Own</p>"}.get(k, d),
	)
	webshop.mark_rental_item({"doc": ordinary})
	assert ordinary.website_content == "<p>Own</p>"  # untouched
	other = types.SimpleNamespace(doctype="Blog Post", website_content="x", get=lambda k, d=None: None)
	webshop.mark_rental_item({"doc": other})
	assert other.website_content == "x"
	assert webshop.mark_rental_item({}) is None  # a page with no document
	service.is_enabled = lambda: False  # the public booking is off: nothing is added
	closed = types.SimpleNamespace(
		doctype="Website Item", website_content="", get=lambda k, d=None: {"item_code": "CRANE"}.get(k, d)
	)
	webshop.mark_rental_item({"doc": closed})
	assert closed.website_content == ""


def test_the_script_does_nothing_without_the_marker_and_uses_the_webshop_selectors():
	js = read("public/js/rental_widget.js")
	assert 'document.querySelector("[data-foss-rental]")' in js and js.index("[data-foss-rental]") < js.index(
		".item-cart"
	)
	assert "if (!marker) {\n\t\treturn;\n\t}" in js  # a page without the marker: nothing happens
	assert ".item-cart[data-variant-item-code]" in js and ".btn-add-to-cart, .btn-view-in-cart" in js
	assert (
		"innerHTML" not in js
		and "outerHTML" not in js
		and "insertAdjacentHTML" not in js
		and "document.write" not in js
	)
	assert "XMLHttpRequest" not in js and "fetch(" not in js  # no request of its own: the frame is the form
	assert (
		'createElement("style")' not in js and "rental_frame.css" in js
	)  # the framed page allows no inline style
	assert (
		re.search(r"embed", js) and "/^\\/[A-Za-z0-9_-]+\\/embed\\/" in js
	)  # only an address of the booking embed is framed


def test_the_hooks_register_the_context_hook_and_the_cache_clear():
	hooks = read("hooks.py")
	assert 'update_website_context = ["foss_booking.webshop.mark_rental_item"]' in hooks
	assert '"foss_booking.webshop.clear_product_pages"' in hooks


def test_the_public_rental_page_names_the_rate_of_the_quote():
	service = read("pages/service.py")
	body = service[service.index("def rental_from_text") : service.index("def _service_row")]
	assert "rates.rate_of(event)" in body and "event.price" not in body
