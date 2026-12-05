"""The colours of the embed (plan 0b, reduced by the redo PR2). The booking pages on the site shell take their colours
from the site theme (`public/css/booking.css` maps the Website Kit and Frappe variables); where a site has neither, and
always in the embed for other sites, the light values written in `booking.css` apply. `LIGHT` is the same set, so a
test can check that the stylesheet and this module agree and that every text keeps WCAG 2.x AA contrast. The charts of
the Workspace use `LIGHT["brand"]`. Pure: standard library only.
"""

import re

AA = 4.5  # WCAG 2.x AA for normal text

LIGHT = {
	"brand": "#4a3fb0",  # the button (blue-violet: never mistaken for the red of a danger)
	"on_brand": "#ffffff",  # the text on the brand colour
	"brand_text": "#4a3fb0",  # the brand colour as text and links
	"text": "#1f2328",
	"muted": "#5a6169",
	"surface": "#ffffff",  # the page, inputs, plain buttons
	"surface_alt": "#f3f4f6",  # cards and the key facts block
	"border": "#d8dce0",  # not a text colour: no ratio is required
	"success": "#1e6b35",
	"warn": "#8a4b00",
	"danger": "#b3261e",
}
# (foreground, background) pairs of a text colour on the surface it is drawn on; each needs AA.
TEXT_PAIRS = tuple(
	(text, ground)
	for text in ("text", "muted", "brand_text", "success", "warn", "danger")
	for ground in ("surface", "surface_alt")
) + (("on_brand", "brand"),)
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")


def parse_hex(value):
	"""`(r, g, b)` of `#rgb` or `#rrggbb`; ValueError for anything else."""
	text = (value or "").strip() if isinstance(value, str) else ""
	if not _HEX.fullmatch(text):
		raise ValueError(f"not a hex colour: {value!r}")
	digits = text[1:]
	if len(digits) == 3:
		digits = "".join(ch * 2 for ch in digits)
	return tuple(int(digits[i : i + 2], 16) for i in (0, 2, 4))


def _channel(value):
	value /= 255
	return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def luminance(value):
	"""WCAG relative luminance of a hex colour."""
	r, g, b = (_channel(c) for c in parse_hex(value))
	return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(foreground, background):
	"""WCAG contrast ratio, 1 to 21."""
	a, b = luminance(foreground), luminance(background)
	high, low = max(a, b), min(a, b)
	return (high + 0.05) / (low + 0.05)


def failing_pairs(palette=None):
	"""The `(foreground, background, ratio)` of every text pair under AA; an empty list = accessible."""
	palette = palette or LIGHT
	return [
		(fg, bg, round(contrast(palette[fg], palette[bg]), 2))
		for fg, bg in TEXT_PAIRS
		if contrast(palette[fg], palette[bg]) < AA
	]
