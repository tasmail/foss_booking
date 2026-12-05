"""The mail texts as standard Email Template records (plan f). Pure: standard library, `markupsafe` and the app's pure
modules, no Frappe.

One record per text kind (`rules.KINDS`) and language: "Booking: <kind> (<language>)", 16 x 3 = 48, `use_html` on.
The shipped content is made here from `default_texts` (the greeting and the sentence of a kind) with the booking
summary, the buttons and the policy line inside the template, so the owner sees and edits the whole mail in the
standard Email Template form. The installer adds only the missing records; an existing one is never overwritten.

Rendering: the subject and the body are Jinja, rendered by Frappe's sandboxed environment like every ERPNext Email
Template. That environment does NOT escape values, so `escaped` turns every value of the context into escaped markup
first: a value typed by a booker can never become markup, and a `{{ ... }}` inside a value is never evaluated. The
subject is made one clean line afterwards. The mail is wrapped by Frappe's standard container (`frappe.sendmail` with
a header): logo and footer come from the Email Account, the text part is derived by Frappe.
"""

import re
from html import escape

from markupsafe import Markup

from foss_booking.default_texts import TEXTS
from foss_booking.notify.content import clean_line
from foss_booking.notify.wording import words
from foss_booking.rules import KINDS, LANGUAGES, PLACEHOLDER_ALIASES

NAME = "Booking: {kind} ({language})"
MANAGE_KINDS = frozenset({"confirmation", "reminder", "rescheduled", "manage_link", "rental_received"})
DATA_KINDS = frozenset({"export_link", "erase_link"})
POLICY_KINDS = frozenset({"confirmation", "reminder", "rescheduled", "manage_link"})
INDICATOR = {  # the colour of the header line of the standard wrapper; every other kind is blue
	"confirmation": "green",
	"owner_update": "green",
	"cancelled": "red",
	"owner_cancelled": "red",
	"rental_declined": "red",
	"owner_attention": "orange",
	"rental_expired": "orange",
}
SIGNATURE = "{{ business_name }}"
HELP = (  # a Jinja comment at the top of a shipped template: not rendered, read by the owner in the editor
	"{# Values of this mail: booker_name, event_title, start_local, location, resource, business_name, manage_link, "
	"confirm_link, cancel_link, reschedule_link, data_link, desk_link, summary (label, value, link rows), policy. "
	"Any other name, a field of the Booking too, is printed as it is written. #}\n"
)
_LINK_PLACEHOLDER = re.compile(r"\{\{\s*(manage_link|confirm_link|data_link)\s*\}\}")
_SUMMARY = (
	"{% if summary %}\n"
	'<table class="table table-bordered" cellpadding="0" cellspacing="0">\n'
	"{% for label, value, href in summary %}"
	'<tr><td class="text-muted">{{ label }}</td>'
	'<td><strong>{% if href %}<a href="{{ href }}">{{ value }}</a>{% else %}{{ value }}{% endif %}</strong></td></tr>\n'
	"{% endfor %}</table>\n"
	"{% endif %}\n"
)
_POLICY = '{% if policy %}<p class="text-muted">{{ policy }}</p>{% endif %}\n'


def template_name(kind, language):
	"""The name of the Email Template of a kind in a language."""
	return NAME.format(kind=kind, language=language)


def indicator(kind):
	return INDICATOR.get(kind, "blue")


def _button(variable, label, primary, address=""):
	"""A button; under the main one its address as text: Frappe's text part keeps the words of a link, not its address."""
	klass = "btn btn-primary" if primary else "btn"
	shown = (  # a long address breaks anywhere, so a phone shows no sideways scroll
		f'<p class="text-muted" style="overflow-wrap:anywhere;word-break:break-word">{escape(address)} {{{{ {variable} }}}}</p>'
		if address
		else ""
	)
	return (
		f'{{% if {variable} %}}<p><a class="{klass}" href="{{{{ {variable} }}}}">{escape(label)}</a></p>{shown}'
		"{% endif %}\n"
	)


def buttons(kind, language):
	"""The Jinja of the buttons of a kind: plain `<a>` links (the standard mail style sheet gives them the button look);
	a button whose link is empty in the context is left out."""
	label, address = words(language)["button"], words(language)["open_address"]
	if kind == "confirm_link":
		return _button("confirm_link", label["confirm"], True, address)
	if kind == "owner_rental_new":
		return _button("desk_link", label["desk"], True, address)
	if kind in DATA_KINDS:  # the shipped text already shows the address of a data mail
		return _button("data_link", label["export" if kind == "export_link" else "erase"], True)
	if kind in MANAGE_KINDS:
		return (
			_button("manage_link", label["manage"], True, address)
			+ _button("cancel_link", label["cancel"], False)
			+ _button("reschedule_link", label["reschedule"], False)
		)
	return ""


def text_to_html(text):
	"""The HTML of a plain mail text of the earlier table: paragraphs (a blank line apart) become `<p>`, line ends
	`<br>`; everything is escaped, the `{{ name }}` placeholders stay as they are (the same syntax in Jinja), and a
	link placeholder becomes a link to itself."""
	out = []
	for paragraph in str(text or "").replace("\r\n", "\n").split("\n\n"):
		if not paragraph.strip():
			continue
		html = escape(paragraph.strip(), quote=False).replace("\n", "<br>\n")
		html = _LINK_PLACEHOLDER.sub(
			lambda m: f'<a href="{{{{ {m.group(1)} }}}}">{{{{ {m.group(1)} }}}}</a>', html
		)
		out.append(f"<p>{html}</p>\n")
	return "".join(out)


def build(kind, language, subject, body):
	"""`(subject, html)` of the Email Template of a kind: the text (without its signature line), the booking summary,
	the buttons, the policy line, then the signature."""
	if kind not in KINDS:
		raise ValueError(f"unknown kind: {kind!r}")
	text = str(body or "").replace("\r\n", "\n").rstrip()
	signature = ""
	if text.endswith("\n\n" + SIGNATURE):
		text, signature = text[: -len(SIGNATURE)].rstrip(), f"<p>{SIGNATURE}</p>\n"
	blocks = [HELP, text_to_html(text)]
	if kind not in DATA_KINDS:
		blocks.append(_SUMMARY)
	blocks.append(buttons(kind, language))
	if kind in POLICY_KINDS:
		blocks.append(_POLICY)
	blocks.append(signature)
	return str(subject or "").strip(), "".join(blocks)


def default_template(kind, language):
	"""`(subject, html)` of the shipped template of a kind in a language (English for an unknown language)."""
	language = language if language in TEXTS else "en"
	return build(kind, language, *TEXTS[language][kind])


def missing_templates(existing):
	"""`(name, subject, html)` of every shipped template whose name is not in `existing`."""
	have = set(existing)
	return [
		(template_name(kind, language), *default_template(kind, language))
		for language in LANGUAGES
		for kind in KINDS
		if template_name(kind, language) not in have
	]


def _same(left, right):
	return " ".join(str(left or "").split()) == " ".join(str(right or "").split())


def is_edited(kind, language, subject, body):
	"""Whether a stored text of the earlier table differs from the shipped one (an empty subject or body was never
	used: the shipped text was sent instead)."""
	if not (str(subject or "").strip() and str(body or "").strip()):
		return False
	shipped = TEXTS.get(language, {}).get(kind)
	return not shipped or not (_same(subject, shipped[0]) and _same(body, shipped[1]))


def escaped(value):
	"""A context value as escaped markup: strings are escaped once, lists and tuples item by item, numbers stay."""
	if isinstance(value, Markup):
		return value
	if isinstance(value, str):
		return Markup(escape(value, quote=True))
	if isinstance(value, list | tuple):
		return type(value)(escaped(item) for item in value)
	return value


def context(kind, values, links=None, summary=(), *, rental=False, policy="", desk_link=""):
	"""The context of a mail: the values of `rules.PLACEHOLDERS` (and their old names), the cancel and reschedule
	links (no reschedule for a rental: the business moves it), the Desk link of a new rental request, the summary rows
	and the policy line (none for a rental)."""
	links = links or {}
	out = {**values, **{old: values.get(new, "") for old, new in PLACEHOLDER_ALIASES.items()}}
	out.update(
		cancel_link=links.get("cancel_link", ""),
		reschedule_link="" if rental else links.get("reschedule_link", ""),
		desk_link=desk_link if kind == "owner_rental_new" else "",
		summary=list(summary),
		policy="" if rental else policy,
	)
	return out


def render(subject, body, context, render_template):
	"""`(subject, html)` of a template with `context`; `render_template` is Frappe's (`frappe.render_template`). The
	values are escaped before rendering; the subject becomes one clean line (entities turned back into text)."""
	safe = {key: escaped(value) for key, value in context.items()}
	return clean_line(render_template(subject, safe)), render_template(body, safe)


def render_mail(kind, language, template, context, render_template, on_error=None):
	"""`(subject, html)` of a mail from its template `(subject, body)`. An edited template that fails to render is
	replaced by the shipped one (`on_error` is called with the exception, to log it), so the customer still gets the
	mail; so is a data mail whose edited text lost its one-time link (the whole point of that mail)."""
	try:
		subject, html = render(*template, context, render_template)
	except Exception as error:  # noqa: BLE001 - an owner's template must not cost the customer the mail
		if on_error:
			on_error(error)
		return render(*default_template(kind, language), context, render_template)
	link = context.get("data_link")
	if kind in DATA_KINDS and link and escaped(link) not in html:
		subject, html = render(*default_template(kind, language), context, render_template)
	return subject, html


def plain_summary(subject, rows):
	"""The text of the calendar file's description: the subject and the summary rows, one per line."""
	return "\n".join([subject] + [f"{label}: {value}" for label, value, _href in rows])
