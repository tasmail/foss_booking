"""The hook that ties this app to `website_kit` without either app requiring the other (nothing is imported from the
kit): `kit_contribution`, declared here as the hook `website_kit_partners`, gives the kit the address of the booking
pages for its sitemap and `llms.txt`. The menu entry is a standard Top Bar Item of Website Settings (`install.py`); the
pages take their look from the site theme, so the kit's colour hook is no longer read (PR2).
"""

import frappe

LABEL = "Online booking"


def kit_contribution(lang=None):
	"""The entry of the booking pages for the kit: `{label, path, indexable}`, or None while the public booking is off.
	The path follows the public route of the settings, never a literal."""
	settings = frappe.get_cached_doc("Booking Settings")
	if not settings.enabled:
		return None
	route = (settings.public_route or "book").strip("/")
	return {
		"label": frappe._(LABEL, lang) if lang else frappe._(LABEL),
		"path": f"/{route}",
		"indexable": bool(settings.allow_indexing),
	}
