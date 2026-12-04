"""The Webshop product page of a rental product: a marker, rendered on the server, that the page script turns into the
rental request form in place of "Add to Cart". Nothing here imports Webshop or ERPNext: the hook `update_website_context`
sees the Website Item of the page, and only a Website Item whose Item belongs to a PUBLISHED rental service gets the
marker. Every other page (other products, other doctypes, a site without Webshop) is left exactly as it is, and there is
no request of any kind from it. Without a script the marker is a visible link to the public rental page.

The form is the public rental page itself in a frame (`/<route>/embed/<slug>`, same origin): the same checks, quote,
limits, consent and result view, one request per submission."""

import re
from html import escape

import frappe
from frappe import _

SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
ROUTE = re.compile(
	r"^[A-Za-z0-9_-]+$"
)  # the form is framed only for a plain one-word public route (the script checks the same)
LANGUAGES = ("uk", "ru", "en")
ASSET_PATH = "/assets/foss_booking"


def rental_slug(item_code):
	"""The name (slug) of the published rental service whose Item is `item_code`, or None."""
	if not item_code:
		return None
	slug = frappe.db.get_value(
		"Booking Event Type",
		{"item_doctype": "Item", "item": item_code, "booking_mode": "Rental", "is_published": 1},
		"name",
	)
	return slug if slug and SLUG.match(slug) else None


def marker(slug, route, lang):
	"""The HTML added after the content of the product page: the data the page script needs (the slug, the address of the
	form, the language) and the link that stays when the script does not run. Every value is escaped."""
	lang = lang if lang in LANGUAGES else "en"
	base = f"/{route}"
	page = f"{base}/{slug}?lang={lang}"
	frame = f"{base}/embed/{slug}?lang={lang}"
	title = _("Request this machine")
	link = f'<p class="foss-rental-link"><a class="btn btn-primary" href="{escape(page)}">{escape(title)}</a></p>'
	if not ROUTE.match(
		route
	):  # a public route with a slash or a dot: the plain link only, no script is loaded
		return f'<div class="foss-rental">{link}</div>'
	return (
		f'<div class="foss-rental" data-foss-rental data-frame="{escape(frame)}" '
		f'data-title="{escape(title)}">{link}</div>'
		f'<link rel="stylesheet" href="{ASSET_PATH}/css/rental_widget.css">'
		f'<script src="{ASSET_PATH}/js/rental_widget.js" defer></script>'
	)


def mark_rental_item(context):
	"""`update_website_context` hook: add the marker to the page of a Website Item that is a rental product."""
	doc = context.get("doc")
	if not doc or getattr(doc, "doctype", None) != "Website Item":
		return
	from foss_booking.pages import service

	if not service.is_enabled():
		return
	if "foss-rental" in (doc.get("website_content") or ""):
		return  # the hook ran twice on this document
	slug = rental_slug(doc.get("item_code"))
	if slug:
		doc.website_content = (doc.get("website_content") or "") + marker(
			slug, service.route(), frappe.local.lang
		)
	return


def clear_product_pages(doc=None, method=None):
	"""A rental service was saved or deleted: the cached product pages are made again (they hold the marker)."""
	from frappe.website.utils import clear_website_cache

	clear_website_cache()
