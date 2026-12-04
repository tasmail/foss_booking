"""Design tokens of the app (plan 0b): one set of values for the e-mails, the reports' print formats and, from M4, the
public pages and the embed. Pure: standard library only, no Frappe, no dependency on `website_kit` (a site that has
the kit may feed its own colours through `apply_brand`).

A token set is `{"light": {...}, "dark": {...}, "radius": {...}, "space": {...}, "font": {...}}`. Colours are
`#rrggbb`. Every text colour is checked against the surfaces it is used on (`TEXT_PAIRS`): WCAG 2.x AA, a ratio of at
least 4.5. The owner's brand colour (`apply_brand`) is validated, then darkened (light) or lightened (dark) until the
button text and the brand text keep that ratio, so no setting can make a page or a mail unreadable.
"""

import re
from copy import deepcopy

AA = 4.5  # WCAG 2.x AA for normal text
BUTTON_TEXT = {"light": "#ffffff", "dark": "#111111"}

LIGHT = {
	"brand": "#4a3fb0",  # the button and the header band (blue-violet: never mistaken for the red of a danger)
	"on_brand": "#ffffff",  # the text on the brand colour
	"brand_text": "#4a3fb0",  # the brand colour as text on a surface
	"band": "#4a3fb0",  # the header band of a mail: the owner's raw brand colour
	"on_band": "#ffffff",  # the text on the band, black or white by contrast
	"text": "#1f2328",
	"muted": "#5a6169",
	"bg": "#f3f4f6",  # the page behind the card
	"surface": "#ffffff",  # the card
	"surface_alt": "#f3f2f9",  # the key facts block
	"border": "#d8dce0",  # not a text colour: no ratio is required
	"link": "#0b57d0",
	"success": "#1e6b35",
	"warn": "#8a4b00",
	"danger": "#b3261e",
}
DARK = {
	"brand": "#b9b3f7",
	"on_brand": "#111111",
	"brand_text": "#b9b3f7",
	"band": "#27282b",  # the dark mode keeps a muted band (the brand colour is the text on it)
	"on_band": "#b9b3f7",
	"text": "#ececec",
	"muted": "#b0b6bd",
	"bg": "#121212",
	"surface": "#1e1f21",
	"surface_alt": "#27282b",
	"border": "#3a3d41",
	"link": "#8ab4f8",
	"success": "#7fd196",
	"warn": "#f0b45a",
	"danger": "#f2a29c",
}
RADIUS = {"sm": "4px", "md": "8px", "lg": "12px"}
SPACE = {"1": "4px", "2": "8px", "3": "12px", "4": "16px", "5": "24px", "6": "32px"}
FONT = {  # system fonts only: no external font is loaded (privacy)
	"sans": "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif",
	"mono": "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
}
# (foreground, background) pairs of a text colour on the surface it is drawn on; each needs AA in light and dark.
TEXT_PAIRS = (
	("text", "bg"),
	("text", "surface"),
	("text", "surface_alt"),
	("muted", "bg"),
	("muted", "surface"),
	("muted", "surface_alt"),
	("on_brand", "brand"),
	("on_band", "band"),
	("brand_text", "surface"),
	("brand_text", "surface_alt"),
	("link", "surface"),
	("link", "surface_alt"),
	("success", "surface"),
	("warn", "surface"),
	("danger", "surface"),
)
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")
_IMAGE_PATH = re.compile(r"/(?!/)[^\s\"'<>\\]*")
_IMAGE_URL = re.compile(r"https://[^\s\"'<>\\/]+(?:/[^\s\"'<>\\]*)?")


def default_tokens():
	"""A fresh copy of the neutral token set."""
	return {
		"light": dict(LIGHT),
		"dark": dict(DARK),
		"radius": dict(RADIUS),
		"space": dict(SPACE),
		"font": dict(FONT),
		"logo": "",
		"business_name": "",
	}


# --- colour maths ------------------------------------------------------------------------------------------------


def parse_hex(value):
	"""`(r, g, b)` of `#rgb` or `#rrggbb`; ValueError for anything else."""
	text = (value or "").strip() if isinstance(value, str) else ""
	if not _HEX.fullmatch(text):
		raise ValueError(f"not a hex colour: {value!r}")
	digits = text[1:]
	if len(digits) == 3:
		digits = "".join(ch * 2 for ch in digits)
	return tuple(int(digits[i : i + 2], 16) for i in (0, 2, 4))


def to_hex(rgb):
	return "#" + "".join(f"{max(0, min(255, round(c))):02x}" for c in rgb)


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


def mix(first, second, amount):
	"""`first` moved `amount` (0 to 1) of the way to `second`."""
	one, two = parse_hex(first), parse_hex(second)
	return to_hex(tuple(a + (b - a) * amount for a, b in zip(one, two, strict=True)))


def passes(foreground, background, ratio=AA):
	return contrast(foreground, background) >= ratio


def failing_pairs(tokens):
	"""The `(mode, foreground, background, ratio)` of every text pair under AA; an empty list = accessible."""
	bad = []
	for mode in ("light", "dark"):
		for fg, bg in TEXT_PAIRS:
			ratio = contrast(tokens[mode][fg], tokens[mode][bg])
			if ratio < AA:
				bad.append((mode, fg, bg, round(ratio, 2)))
	return bad


# --- the owner's brand ---------------------------------------------------------------------------------------------


def valid_brand_colour(value):
	"""The colour as `#rrggbb` in lower case, or None when it is not a hex colour."""
	try:
		return to_hex(parse_hex(value))
	except ValueError:
		return None


def _toward(colour, target, grounds, text_on):
	"""`colour` mixed toward `target` in small steps until it keeps AA against every ground in `grounds` (as text) and
	`text_on` keeps AA on it (as a button); the target itself always passes."""
	for step in range(0, 101, 2):
		candidate = mix(colour, target, step / 100)
		if all(passes(candidate, ground) for ground in grounds) and passes(text_on, candidate):
			return candidate
	return target


def derive_brand(colour):
	"""`(light, dark)`: the brand colour for the light mode (darkened until white button text and the colour as text
	on the card and the facts block keep AA) and for the dark mode (lightened until dark button text and the colour as
	text on the dark surfaces keep AA). An unchanged colour is returned unchanged."""
	colour = valid_brand_colour(colour)
	if colour is None:
		raise ValueError("not a hex colour")
	light = _toward(colour, "#000000", (LIGHT["surface"], LIGHT["surface_alt"]), BUTTON_TEXT["light"])
	dark = _toward(colour, "#ffffff", (DARK["surface"], DARK["surface_alt"]), BUTTON_TEXT["dark"])
	return light, dark


IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".webp")  # what Gmail and Outlook render; never SVG


def is_safe_address(url, base=""):
	"""The address when it is safe for an e-mail and a page: `https://host/path`, or a site path `/files/x.png` (made
	absolute with `base` when one is given). A private file, `http:`, `data:`, `javascript:`, a protocol-relative
	`//host` address and anything with a quote, a space or a bracket return an empty string. The type is not checked."""
	text = (url or "").strip() if isinstance(url, str) else ""
	if not text or len(text) > 500 or text.lower().startswith("/private/"):
		return ""
	if _IMAGE_URL.fullmatch(text):
		return text
	if _IMAGE_PATH.fullmatch(text):
		return f"{base.rstrip('/')}{text}" if base else text
	return ""


def has_image_type(url):
	"""Whether the path of the address ends in one of `IMAGE_TYPES` (a query string is ignored)."""
	path = (url or "").split("?", 1)[0].split("#", 1)[0].lower()
	return path.endswith(IMAGE_TYPES)


def safe_image_url(url, base=""):
	"""The logo address when it is safe (`is_safe_address`) and a PNG, JPG, GIF or WEBP file; else an empty string."""
	address = is_safe_address(url, base)
	return address if address and has_image_type(address) else ""


def best_text(background):
	"""White or black, whichever reads better on `background` (always at least 4.58: AA for any colour)."""
	return "#ffffff" if contrast("#ffffff", background) >= contrast("#000000", background) else "#000000"


def apply_brand(tokens, brand_colour=None, logo=None, business_name=None, base=""):
	"""A copy of `tokens` with the owner's brand colour (validated, then made accessible), logo and business name.
	An invalid colour is ignored (the neutral brand stays); an unsafe logo address becomes empty."""
	result = deepcopy(tokens)
	colour = valid_brand_colour(brand_colour) if brand_colour else None
	if colour:
		light, dark = derive_brand(colour)
		for mode, value in (("light", light), ("dark", dark)):
			result[mode]["brand"] = value
			result[mode]["brand_text"] = value
		result["light"]["band"] = (
			colour  # the header band keeps the raw colour; only text and fills are adjusted
		)
		result["light"]["on_band"] = best_text(colour)
		result["dark"]["on_band"] = dark
	result["logo"] = safe_image_url(logo, base)
	result["business_name"] = " ".join(str(business_name or "").split())[:200]
	return result


# --- output --------------------------------------------------------------------------------------------------------


def _declarations(values, indent):
	return "".join(f"{indent}--fb-{name.replace('_', '-')}: {value};\n" for name, value in values.items())


def css_variables(tokens, selector=":root"):
	"""CSS custom properties for the pages (M4): the light values on `selector`, the dark ones under
	`prefers-color-scheme: dark` (unless the page forces `data-theme="light"`) and under `data-theme="dark"`. Names
	are `--fb-<token>`, `--fb-radius-<size>`, `--fb-space-<n>`, `--fb-font-<name>`."""
	shared = {}
	shared.update({f"radius_{k}": v for k, v in tokens["radius"].items()})
	shared.update({f"space_{k}": v for k, v in tokens["space"].items()})
	shared.update({f"font_{k}": v for k, v in tokens["font"].items()})
	light = _declarations({**tokens["light"], **shared}, "\t")
	dark = _declarations(tokens["dark"], "\t\t")
	forced = _declarations(tokens["dark"], "\t")
	return (
		f"{selector} {{\n\tcolor-scheme: light dark;\n{light}}}\n"
		f'@media (prefers-color-scheme: dark) {{\n\t{selector}:not([data-theme="light"]) {{\n{dark}\t}}\n}}\n'
		f'{selector}[data-theme="dark"] {{\n{forced}}}\n'
	)


def email_palette(tokens):
	"""The values the e-mail layout writes inline: `{"light": {...}, "dark": {...}}` of colours, plus the shared
	`radius` and `font` strings. Inline style is the only thing Outlook reads; the dark values go in a media query."""
	return {
		"light": dict(tokens["light"]),
		"dark": dict(tokens["dark"]),
		"radius": tokens["radius"]["md"],
		"radius_lg": tokens["radius"]["lg"],
		"font": tokens["font"]["sans"],
	}
