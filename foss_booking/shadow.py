"""The public address and the pages of the site (milestone M4): which page wins when both exist.

The booking pages answer through a `page_renderer` hook, and custom renderers run BEFORE the renderers of the site
(`www` pages, web pages, web forms, redirects), so while Online Booking is on its pages win and a page of the site at
the same address cannot be reached. `site_resolves` asks the site's own renderers (this app's is switched off for the
question); `warn_if_shadowed` writes the Error Log row that tells the owner, after each migrate and every day.
Needs a site: covered by `tests/integration`.
"""

import frappe

from foss_booking.rules import MSG_ROUTE_SHADOWS

TITLE = "Booking: the public address hides a page of the site"


def site_resolves(route):
	"""Whether the site has a page of its own at `/<route>` (not counting the booking pages)."""
	try:
		from frappe.website.page_renderers.not_found_page import NotFoundPage
		from frappe.website.path_resolver import PathResolver
	except ImportError:  # no website module (the unit stub of Frappe): nothing to ask
		return False

	frappe.flags.fb_skip_renderer = True
	try:
		_endpoint, renderer = PathResolver(route).resolve()
	except Exception:  # noqa: BLE001 - a path that cannot even be resolved is free
		return False
	finally:
		frappe.flags.fb_skip_renderer = False
	return not isinstance(renderer, NotFoundPage)


def warn_if_shadowed():
	"""An Error Log row (once a day) when the booking pages are on and hide a page of the site. Never raises."""
	try:
		settings = frappe.get_cached_doc("Booking Settings")
		route = (settings.public_route or "book").strip("/")
		if not settings.enabled or not site_resolves(route):
			return
		if frappe.db.exists(
			"Error Log", {"method": TITLE, "creation": [">", frappe.utils.add_to_date(None, days=-1)]}
		):
			return
		frappe.log_error(title=TITLE, message=frappe._(MSG_ROUTE_SHADOWS).format(route=route))
	except Exception:  # noqa: BLE001, S110 - a check must never break a migrate or the scheduler
		pass
