"""The two hooks that tie this app to `website_kit` without either app requiring the other (nothing is imported from
the kit; with no kit installed `frappe.get_hooks` returns an empty list and everything below does nothing).

- `effective_colour`: the brand colour of the mails and print formats (the pages take their colours from the site
  theme since the redo PR2; the mails and print formats follow in PR3). The explicit `Booking Settings.brand_colour`
  wins; when it is empty the first valid colour from the hook `foss_booking_brand_colour` (declared by the kit) is
  used; else None, which leaves the app's own default brand (`#4a3fb0`) in `design.apply_brand`. Nothing is stored, so a
  later change of the kit preset is followed and an explicit choice is never confused with a default.
- `kit_contribution`: declared here as the hook `website_kit_partners`; the kit asks it for the address of the booking
  pages for its sitemap and `llms.txt`. The menu entry is a standard Top Bar Item of Website Settings (`install.py`).
"""

import frappe

from foss_booking.design.tokens import valid_brand_colour

LABEL = "Online booking"
HOOK = "foss_booking_brand_colour"


def pick_colour(explicit, candidates):
	"""The explicit colour when there is one, else the first candidate that is a valid hex colour, else None."""
	if explicit:
		return explicit
	for candidate in candidates:
		if candidate and valid_brand_colour(candidate):
			return candidate
	return None


def kit_colours():
	"""The colours offered by the providers of the hook, never raising (a broken provider is skipped)."""
	found = []
	try:
		paths = frappe.get_hooks(HOOK) or []
	except Exception:  # noqa: BLE001  a public page must never fail because of an optional partner
		return found
	for path in paths:
		try:
			found.append(frappe.get_attr(path)())
		except Exception:  # noqa: BLE001, S112  a broken provider is skipped, the others still count
			continue
	return found


def effective_colour(explicit):
	"""The brand colour to hand to `design.apply_brand` (which still makes it readable, AA)."""
	return explicit or pick_colour(explicit, kit_colours())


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
