"""The designed mail (plan 0b): ONE responsive layout for every text kind. Pure: standard library and the engine only.

The rendered text of a kind (`rules.render_text`, values already one clean line each) is wrapped, never changed:

    header (logo or business name) / headline / the text / booking summary / buttons / policy line / footer

`compose` builds those parts ONCE; `render_html` (tables and inline CSS, so Outlook reads it; a dark-mode style block;
`color-scheme` meta; a hidden preheader) and `render_text` (the plain-text alternative) both walk the same parts, so
the two bodies carry the same content in the same order. Everything that comes from a booker or the owner is HTML-escaped
(`html_text`); only the addresses of this app's own public pages become links or buttons, any other address stays text.
No script, no external font and no remote image except the owner's logo (an `https` or site address, else omitted).
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from html import escape

from foss_booking.design import tokens as design
from foss_booking.engine.tz import UTC, resolve_zone
from foss_booking.notify.layout_texts import STRINGS
from foss_booking.rules import KINDS

BOOKING_KINDS = frozenset(KINDS) - {"export_link", "erase_link"}  # kinds that describe one booking
POLICY_KINDS = frozenset({"confirmation", "reminder", "rescheduled", "manage_link"})
MANAGE_KINDS = POLICY_KINDS  # the button "Manage booking", and Cancel / Reschedule when the link is live
ACCENT = {  # the colour token of the headline
	"confirmation": "success",
	"owner_update": "success",
	"cancelled": "danger",
	"owner_cancelled": "danger",
	"owner_attention": "warn",
}
STAFF_KINDS = frozenset({"owner_new", "owner_cancelled", "owner_update", "owner_attention"})
DATA_KINDS = frozenset({"export_link", "erase_link"})
_URL = re.compile(r"https?://[^\s<]+")
WRAP = "word-break:break-word;overflow-wrap:anywhere;"  # a very long word never widens the mail


@dataclass(frozen=True)
class Summary:
	"""What the booking summary block shows. `start`, `end` are aware; `specialists` are names (owner data)."""

	service: str
	specialists: tuple
	start: datetime
	end: datetime
	booker_zone: str
	business_zone: str
	duration_minutes: int = 0
	place: str = ""
	video_link: str = ""  # an https address of the owner's video room: the only place link that is clickable


@dataclass(frozen=True)
class MailContext:
	"""Everything the layout needs besides the rendered text. `links` holds `manage_link`, `confirm_link`,
	`cancel_link`, `reschedule_link`, `data_link` (empty = none); a link is used only when it starts with
	`own_prefix`. Cutoffs are hours (None = say nothing about the policy)."""

	language: str = "en"
	business_name: str = ""
	contact_email: str = ""
	footer_text: str = ""
	tokens: dict = field(default_factory=design.default_tokens)
	summary: Summary | None = None
	links: dict = field(default_factory=dict)
	own_prefix: str = ""
	cancel_cutoff_hours: int | None = None
	reschedule_cutoff_hours: int | None = None


@dataclass
class Parts:
	"""The content of a mail in reading order; both bodies are made from it."""

	kind: str
	language: str
	business_name: str
	logo: str
	headline: str
	paragraphs: list  # plain paragraphs of the rendered text
	rows: list  # (label, value, href or "")
	buttons: list  # (label, href, primary)
	policy: str
	footer: list  # plain lines
	contact_email: str
	preheader: str
	accent: str


# --- text helpers --------------------------------------------------------------------------------------------------


def words(language):
	return STRINGS.get(language) or STRINGS["en"]


def format_when(instant, zone_name, fallback, language):
	"""`Monday, 1 March 2027, 14:00 (Europe/Kyiv)` in the language; the fallback zone when the name is unknown."""
	zone = resolve_zone(zone_name, fallback)
	local = instant.astimezone(zone)
	text = words(language)
	day = f"{text['weekdays'][local.weekday()]}, {local.day} {text['months'][local.month - 1]} {local.year}"
	return f"{day}, {local:%H:%M} ({zone.key})"


def _wall(instant, zone_name, fallback):
	return instant.astimezone(resolve_zone(zone_name, fallback)).strftime("%Y-%m-%d %H:%M")


def policy_line(language, cancel_hours, move_hours):
	"""The cancel and reschedule line from the cutoffs of the service; None when they are not known."""
	if cancel_hours is None or move_hours is None:
		return ""
	text = words(language)
	cancel_hours, move_hours = int(cancel_hours), int(move_hours)
	if cancel_hours == move_hours:
		if not cancel_hours:
			return text["policy_same_zero"]
		return text["policy_same"].format(n=cancel_hours)
	cancel = text["cancel_up_to"].format(n=cancel_hours) if cancel_hours else text["cancel_until"]
	move = text["move_up_to"].format(n=move_hours) if move_hours else text["move_until"]
	return text["policy_diff"].format(cancel=cancel, move=move)


def _own(url, prefix):
	return bool(url) and bool(prefix) and url.startswith(prefix)


def _summary_rows(summary, kind, language):
	text, label = words(language), words(language)["label"]
	rows = []
	if summary.service:
		rows.append((label["service"], summary.service, ""))
	names = [name for name in summary.specialists if name]
	if names:
		rows.append((label["specialist" if len(names) == 1 else "specialists"], ", ".join(names), ""))
	fallback = summary.business_zone or "UTC"
	start = summary.start.astimezone(UTC)
	mine = summary.booker_zone or fallback
	rows.append((label["when"], format_when(start, mine, fallback, language), ""))
	if _wall(start, mine, fallback) != _wall(start, fallback, fallback) and summary.business_zone:
		rows.append((label["when_business"], format_when(start, fallback, fallback, language), ""))
	if summary.duration_minutes:
		rows.append((label["duration"], text["minutes"].format(n=summary.duration_minutes), ""))
	if summary.place:
		link = summary.video_link if summary.video_link.startswith("https://") else ""
		rows.append((label["place"], summary.place, link if link == summary.place else ""))
	return rows


def _buttons(kind, language, context):
	text, links = words(language)["button"], context.links
	prefix = context.own_prefix
	buttons = []
	if kind == "confirm_link" and _own(links.get("confirm_link"), prefix):
		buttons.append((text["confirm"], links["confirm_link"], True))
	elif kind in MANAGE_KINDS and _own(links.get("manage_link"), prefix):
		buttons.append((text["manage"], links["manage_link"], True))
		for key, name in (("cancel_link", "cancel"), ("reschedule_link", "reschedule")):
			if _own(links.get(key), prefix):
				buttons.append((text[name], links[key], False))
	elif kind in DATA_KINDS and _own(links.get("data_link"), prefix):
		buttons.append((text["export" if kind == "export_link" else "erase"], links["data_link"], True))
	return buttons


def _preheader(kind, language, context, paragraphs):
	if context.summary and context.summary.service:
		when = format_when(
			context.summary.start,
			context.summary.booker_zone,
			context.summary.business_zone or "UTC",
			language,
		)
		return f"{context.summary.service}, {when}"[:140]
	return (paragraphs[0].split("\n")[0] if paragraphs else words(language)["headline"][kind])[:140]


def compose(kind, plain, context):
	"""The `Parts` of a mail of `kind` around the rendered text `plain`."""
	language = context.language if context.language in STRINGS else "en"
	text = words(language)
	paragraphs = [p.strip() for p in plain.replace("\r\n", "\n").split("\n\n") if p.strip()]
	if len(paragraphs) > 1 and context.business_name and paragraphs[-1] == context.business_name:
		paragraphs.pop()  # the signature line of the shipped texts: the header and the footer name the business
	summary = context.summary if kind in BOOKING_KINDS else None
	audience = "data" if kind in DATA_KINDS else "staff" if kind in STAFF_KINDS else "booker"
	business = context.business_name
	footer = []
	if context.footer_text.strip():
		footer.append(" ".join(context.footer_text.split()))
	footer.append(text["neutral"][audience].format(business=business or "").replace(": .", "."))
	return Parts(
		kind=kind,
		language=language,
		business_name=business,
		logo=design.safe_image_url(context.tokens.get("logo", "")),
		headline=text["headline"][kind],
		paragraphs=paragraphs,
		rows=_summary_rows(summary, kind, language) if summary else [],
		buttons=_buttons(kind, language, context),
		policy=(
			policy_line(language, context.cancel_cutoff_hours, context.reschedule_cutoff_hours)
			if kind in POLICY_KINDS
			else ""
		),
		footer=footer,
		contact_email=context.contact_email,
		preheader=_preheader(kind, language, context, paragraphs),
		accent=ACCENT.get(kind, "brand_text"),
	)


# --- the plain-text alternative -------------------------------------------------------------------------------------


def render_text(parts):
	"""The plain-text alternative: the same parts in the same order as the HTML."""
	blocks = []
	if parts.business_name:
		blocks.append(parts.business_name)
	blocks.append(parts.headline)
	blocks.extend(parts.paragraphs)
	if parts.rows:
		blocks.append("\n".join(f"{label}: {value}" for label, value, _href in parts.rows))
	if parts.buttons:
		blocks.append("\n".join(f"{label}: {href}" for label, href, _primary in parts.buttons))
	if parts.policy:
		blocks.append(parts.policy)
	foot = list(parts.footer)
	if parts.contact_email:
		foot.insert(0, parts.contact_email)
	blocks.append("-- \n" + "\n".join(foot))
	return "\n\n".join(blocks) + "\n"


# --- HTML ----------------------------------------------------------------------------------------------------------


def html_text(plain, own_prefix=None, link_attrs=""):
	"""The HTML of a finished plain text: everything is escaped, the addresses that start with `own_prefix` (the
	public pages of this app) become links, any other address stays plain text, line ends become `<br>`."""
	own = escape(own_prefix) if own_prefix else None

	def link(match):
		url = match.group(0)
		if not own or not url.startswith(own):
			return url
		tail = len(url) - len(url.rstrip(".,;:)"))
		url, rest = (url[:-tail], url[-tail:]) if tail else (url, "")
		return f'<a href="{url}"{link_attrs}>{url}</a>{rest}'

	return _URL.sub(link, escape(plain)).replace("\r\n", "\n").replace("\n", "<br>\n")


def _dark_css(palette):
	d = palette["dark"]
	rules = {
		"fb-bg": f"background-color:{d['bg']}",
		"fb-card": f"background-color:{d['surface']};border-color:{d['border']}",
		"fb-alt": f"background-color:{d['surface_alt']}",
		"fb-text": f"color:{d['text']}",
		"fb-muted": f"color:{d['muted']}",
		"fb-band": f"background-color:{d['surface_alt']}",
		"fb-on-band": f"color:{d['brand_text']}",
		"fb-accent-brand": f"color:{d['brand_text']}",
		"fb-accent-success": f"color:{d['success']}",
		"fb-accent-warn": f"color:{d['warn']}",
		"fb-accent-danger": f"color:{d['danger']}",
		"fb-link": f"color:{d['link']}",
		"fb-line": f"border-color:{d['border']}",
		"fb-btn": f"background-color:{d['brand']};border-color:{d['brand']}",
		"fb-btn-text": f"color:{d['on_brand']}",
		"fb-btn2": f"background-color:{d['surface']};border-color:{d['brand']}",
		"fb-btn2-text": f"color:{d['brand_text']}",
	}
	return "".join(
		f".{name}{{{';'.join(f'{item}!important' for item in body.split(';'))}}}\n"
		for name, body in rules.items()
	)


def render_html(parts, tokens, own_prefix=""):
	"""The HTML document of the parts (tables and inline CSS). The dark values are in a `prefers-color-scheme` block
	that overrides the inline light ones through classes."""
	palette = design.email_palette(tokens)
	c, font, radius = palette["light"], palette["font"], palette["radius"]
	e = escape
	base = f"font-family:{font};font-size:16px;line-height:1.5;"
	if parts.logo:
		name = e(parts.business_name or words(parts.language)["logo_alt"], quote=True)
		brand = (
			f'<img src="{e(parts.logo, quote=True)}" alt="{name}" height="40" '
			'style="display:block;border:0;outline:none;height:40px;width:auto;max-width:200px">'
		)
		band_class, band_style = (
			"fb-card",
			f"background-color:{c['surface']};border-bottom:1px solid {c['border']};",
		)
	else:
		brand = e(parts.business_name) if parts.business_name else "&nbsp;"
		band_class, band_style = "fb-band", f"background-color:{c['brand']};"
	head_text = "" if parts.logo else f"color:{c['on_brand']};"
	head_class = "" if parts.logo else " fb-on-band"
	out = [
		"<!DOCTYPE html>\n",
		f'<html lang="{e(parts.language)}" xmlns="http://www.w3.org/1999/xhtml">\n<head>\n',
		'<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n',
		'<meta name="color-scheme" content="light dark">\n<meta name="supported-color-schemes" content="light dark">\n',
		f"<title>{e(parts.headline)}</title>\n<style>\n:root{{color-scheme:light dark;supported-color-schemes:light dark}}\n",
		(
			"@media only screen and (max-width:620px){.fb-pad{padding-left:16px!important;padding-right:16px!important}"
			".fb-outer{padding:0!important}.fb-card{border-radius:0!important}"
			".fb-cta{display:block!important;width:100%!important;margin-right:0!important}"
			".fb-cta a{display:block!important}}\n"
		),
		f"@media (prefers-color-scheme:dark){{\n{_dark_css(palette)}}}\n</style>\n</head>\n",
		f'<body class="fb-bg" style="margin:0;padding:0;background-color:{c["bg"]};">\n',
		(
			'<div style="display:none;font-size:1px;line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden;'
			f'mso-hide:all;">{e(parts.preheader)}</div>\n'
		),
		(
			f'<table role="presentation" class="fb-bg" width="100%" cellpadding="0" cellspacing="0" border="0" '
			f'style="background-color:{c["bg"]};"><tr><td align="center" class="fb-outer" style="padding:24px 12px;">\n'
		),
		'<!--[if mso]><table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->\n',
		(
			f'<table role="presentation" class="fb-card fb-line" width="100%" cellpadding="0" cellspacing="0" border="0" '
			f'style="max-width:600px;margin:0 auto;background-color:{c["surface"]};border:1px solid {c["border"]};'
			f'border-radius:{palette["radius_lg"]};overflow:hidden;">\n'
		),
		(
			f'<tr><td class="{band_class}{head_class} fb-pad" style="{band_style}{head_text}{base}padding:16px 24px;'
			f'font-size:20px;font-weight:bold;{WRAP}">{brand}</td></tr>\n'
		),
		(
			f'<tr><td class="fb-card fb-text fb-pad" style="background-color:{c["surface"]};color:{c["text"]};{base}'
			f'padding:24px 24px 8px 24px;{WRAP}">\n'
		),
		(
			f'<h1 class="fb-accent-{parts.accent.split("_")[0]}" style="margin:0 0 16px 0;font-size:24px;line-height:1.25;'
			f'color:{c[parts.accent]};font-family:{font};{WRAP}">{e(parts.headline)}</h1>\n'
		),
	]
	link_attrs = f' class="fb-link" style="color:{c["link"]};"'
	for paragraph in parts.paragraphs:
		body = html_text(paragraph, own_prefix, link_attrs)
		out.append(f'<p style="margin:0 0 16px 0;{WRAP}">{body}</p>\n')
	if parts.rows:
		out.append(
			f'<table role="presentation" class="fb-alt" width="100%" cellpadding="0" cellspacing="0" border="0" '
			f'style="margin:0 0 16px 0;background-color:{c["surface_alt"]};border-radius:{radius};table-layout:fixed;">\n'
		)
		for label, value, href in parts.rows:
			shown = (
				f'<a class="fb-link" href="{e(href, quote=True)}" style="color:{c["link"]};">{e(value)}</a>'
				if href
				else e(value)
			)
			out.append(
				'<tr><td class="fb-muted" valign="top" width="38%" '
				f'style="padding:8px 8px 8px 16px;color:{c["muted"]};font-size:14px;{WRAP}">{e(label)}</td>'
				f'<td class="fb-text" valign="top" style="padding:8px 16px 8px 0;color:{c["text"]};font-size:15px;'
				f'font-weight:bold;{WRAP}">{shown}</td></tr>\n'
			)
		out.append("</table>\n")
	if parts.buttons:
		out.append('<div style="margin:0 0 8px 0;">\n')
		for label, href, primary in parts.buttons:
			klass, tklass = ("fb-btn", "fb-btn-text") if primary else ("fb-btn2", "fb-btn2-text")
			fill = c["brand"] if primary else c["surface"]
			ink = c["on_brand"] if primary else c["brand_text"]
			out.append(
				f'<table role="presentation" class="fb-cta" cellpadding="0" cellspacing="0" border="0" '
				'style="display:inline-block;margin:0 8px 8px 0;"><tr>'
				f'<td class="{klass}" align="center" bgcolor="{fill}" style="background-color:{fill};'
				f'border:1px solid {c["brand"]};border-radius:{radius};">'
				f'<a class="{tklass}" href="{e(href, quote=True)}" style="display:block;padding:12px 24px;color:{ink};'
				f'font-family:{font};font-size:16px;font-weight:bold;text-decoration:none;{WRAP}">{e(label)}</a>'
				"</td></tr></table>\n"
			)
		out.append("</div>\n")
	if parts.policy:
		out.append(
			f'<p class="fb-muted" style="margin:8px 0 16px 0;color:{c["muted"]};font-size:14px;{WRAP}">'
			f"{e(parts.policy)}</p>\n"
		)
	out.append("</td></tr>\n")
	foot = []
	if parts.contact_email:
		mail = e(parts.contact_email, quote=True)
		foot.append(
			f'<a class="fb-link" href="mailto:{mail}" style="color:{c["link"]};">{e(parts.contact_email)}</a>'
		)
	foot.extend(e(line) for line in parts.footer)
	out.append(
		f'<tr><td class="fb-alt fb-line fb-muted fb-pad" style="background-color:{c["surface_alt"]};'
		f"border-top:1px solid {c['border']};color:{c['muted']};font-family:{font};font-size:13px;line-height:1.5;"
		f'padding:16px 24px;{WRAP}">{"<br>".join(foot)}</td></tr>\n'
	)
	out.append(
		"</table>\n<!--[if mso]></td></tr></table><![endif]-->\n</td></tr></table>\n</body>\n</html>\n"
	)
	return "".join(out)


def render(kind, plain, context, own_prefix=None):
	"""`(html, text)` of the designed mail of `kind` for the rendered text `plain`."""
	prefix = context.own_prefix if own_prefix is None else own_prefix
	parts = compose(kind, plain, context)
	return render_html(parts, context.tokens, prefix), render_text(parts)
