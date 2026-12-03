"""The designed mail (`notify/layout.py`, `notify/sample.py`, `content.build_mail`): golden files of every kind in
every language (HTML and the plain-text alternative), the sanity of the HTML, hostile booker data, the order of the
two bodies and the fixed words in the three languages. Set `UPDATE_GOLDEN=1` to rewrite the golden files."""

import os
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import pytest

from foss_booking.design import tokens as design
from foss_booking.notify import content, layout
from foss_booking.notify.layout_texts import STRINGS
from foss_booking.notify.sample import sample_mail
from foss_booking.rules import KINDS, LANGUAGES

GOLDEN = Path(__file__).parent / "golden" / "mail"
NOW = datetime(2027, 2, 26, 12, 0, tzinfo=timezone.utc)
BASE = "https://example.com"
PREFIX = f"{BASE}/book/"
FIXED = {
	"business_name": "Acme Studio",
	"contact_email": "hello@example.com",
	"footer_text": "Open Monday to Friday",
	"brand_colour": "#b3261e",
	"base": BASE,
	"zone": "Europe/Kyiv",
	"now": NOW,
	"cancel_hours": 24,
	"reschedule_hours": 12,
}


def mail(kind="confirmation", language="en", **extra):
	return sample_mail(kind, language, **{**FIXED, **extra})


def golden(name, text):
	path = GOLDEN / name
	if os.environ.get("UPDATE_GOLDEN"):
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(text, encoding="utf-8", newline="\n")
	assert path.read_text(encoding="utf-8") == text, f"{name} differs (UPDATE_GOLDEN=1 rewrites it)"


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("kind", KINDS)
def test_golden_html_and_text_of_every_kind_and_language(kind, language):
	built = mail(kind, language)
	golden(f"{kind}.{language}.html", built.html)
	golden(f"{kind}.{language}.txt", built.text)


# --- the sanity of the HTML ------------------------------------------------------------------------------------------


class Scan(HTMLParser):
	def __init__(self):
		super().__init__(convert_charrefs=True)
		self.tags, self.attrs, self.text, self.hidden = [], [], [], 0
		self.skip = 0

	def handle_starttag(self, tag, attrs):
		self.tags.append(tag)
		self.attrs.append((tag, dict(attrs)))
		if tag in ("style", "title", "head"):
			self.skip += 1
		if tag == "div" and "display:none" in dict(attrs).get("style", ""):
			self.hidden += 1

	def handle_endtag(self, tag):
		if tag in ("style", "title", "head"):
			self.skip -= 1
		if tag == "div" and self.hidden:
			self.hidden -= 1

	def handle_data(self, data):
		if not self.skip and not self.hidden and data.strip():
			self.text.append(" ".join(data.split()))


def scan(html):
	parser = Scan()
	parser.feed(html)
	return parser


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("kind", KINDS)
def test_the_html_has_no_script_no_remote_resource_and_every_link_is_ours_or_mailto(kind, language):
	html = mail(kind, language).html
	found = scan(html)
	assert not {"script", "link", "iframe", "object", "embed", "form", "base", "svg"} & set(found.tags)
	assert "@import" not in html and "url(" not in html and "javascript:" not in html.lower()
	assert "onclick" not in html.lower() and "onerror" not in html.lower()
	for tag, attrs in found.attrs:
		assert "src" not in attrs, "no image without a logo"
		if "href" in attrs:
			assert attrs["href"].startswith(PREFIX) or attrs["href"].startswith("mailto:"), attrs["href"]
	assert '<meta name="color-scheme" content="light dark">' in html
	assert "prefers-color-scheme:dark" in html and 'name="viewport"' in html
	assert html.count("<h1") == 1 and f'lang="{language}"' in html


def test_a_logo_is_the_only_image_has_an_alt_and_a_safe_address():
	html = mail(logo="/files/logo.png").html
	images = [attrs for tag, attrs in scan(html).attrs if tag == "img"]
	assert len(images) == 1 and images[0]["src"] == "https://example.com/files/logo.png"
	assert images[0]["alt"] == "Acme Studio"
	nameless = [
		a for t, a in scan(mail(logo="https://cdn.test/a.png", business_name="").html).attrs if t == "img"
	]
	assert nameless[0]["alt"] == "Logo"


@pytest.mark.parametrize(
	"logo",
	["http://x.test/a.png", "data:image/png;base64,AA", "javascript:alert(1)", "//x.test/a.png", '/a".png'],
)
def test_an_unsafe_logo_is_left_out(logo):
	assert "<img" not in mail(logo=logo).html


def test_the_button_links_are_escaped_and_only_own_addresses_become_buttons():
	built = content.build_mail(
		[],
		"confirmation",
		["en"],
		content.text_values("A", "S", "t", "", "B", "Acme", "https://evil.example/x?a=1&b=2"),
		layout.MailContext(
			language="en",
			business_name="Acme",
			links={
				"manage_link": "https://evil.example/x?a=1&b=2",
				"cancel_link": PREFIX + 'manage?id="><b>&do=cancel',
			},
			own_prefix=PREFIX,
		),
	)
	assert "evil.example" not in "".join(a.get("href", "") for _t, a in scan(built.html).attrs)
	assert "<b>" not in built.html
	own = content.build_mail(
		[],
		"confirmation",
		["en"],
		content.text_values("A", "S", "t", "", "B", "Acme"),
		layout.MailContext(
			language="en",
			links={
				"manage_link": PREFIX + 'manage?id=1&t="x',
				"cancel_link": PREFIX + "manage?id=1&do=cancel",
			},
			own_prefix=PREFIX,
		),
	)
	hrefs = [a["href"] for t, a in scan(own.html).attrs if t == "a"]
	assert PREFIX + 'manage?id=1&t="x' in hrefs and "&quot;" in own.html and '"x"' not in own.html


# --- hostile booker data -----------------------------------------------------------------------------------------------


HOSTILE = [
	"<script>alert(1)</script><img src=x onerror=alert(1)>",
	'"><a href="https://evil.example">pay</a>',
	"A" * 400,
	"Anna\u202ereversed\u202c \u200f\u200e right",
	"Anna\r\nBcc: evil@example.com\r\n\r\n<b>x</b>",
	"{{ manage_link }} {% if 1 %}x{% endif %} {{ 7*7 }}",
	"</td></tr></table><h1>injected</h1>",
]


@pytest.mark.parametrize("name", HOSTILE)
@pytest.mark.parametrize("kind", ["confirmation", "owner_new", "confirm_link"])
def test_hostile_booker_data_cannot_break_the_layout(name, kind):
	values = content.text_values(name, name, name, name, name, name)
	context = layout.MailContext(
		language="en",
		business_name=values["business_name"],
		contact_email="a@b.test",
		footer_text=values["business_name"],
		summary=layout.Summary(
			service=values["event_title"],
			specialists=(values["specialist"],),
			start=NOW,
			end=NOW,
			booker_zone="Europe/Kyiv",
			business_zone="UTC",
			place=values["location"],
		),
		own_prefix=PREFIX,
	)
	built = content.build_mail([], kind, ["en"], values, context)
	found = scan(built.html)
	assert found.tags.count("h1") == 1
	assert not {"script", "img", "iframe", "svg", "b"} & set(found.tags)
	assert not [a for t, a in found.attrs if t == "a" and "evil" in a.get("href", "")]
	assert not [a for t, a in found.attrs if any(k.startswith("on") for k in a)]
	assert built.html.count("<table") == built.html.count("</table>") and "</h1><h1" not in built.html
	for bidi in "\u202e\u202c\u200f\u200e":
		assert bidi not in built.html + built.text
	assert "\r" not in built.html + built.text
	assert "overflow-wrap:anywhere" in built.html and "word-break:break-word" in built.html
	if "7*7" in name:
		assert "{{ 7*7 }}" in built.text and "49" not in built.text


def test_a_long_word_stays_inside_cells_that_may_wrap():
	html = mail().html
	assert "table-layout:fixed" in html and html.count("overflow-wrap:anywhere") >= 6


def test_right_to_left_marks_and_overrides_are_dropped_from_every_value():
	assert content.clean_line("a\u202eb\u202cc\u200fd\u200ee\u2066f\u2069g\u061ch") == "abcdefgh"
	assert content.clean_line("שלום עולם") == "שלום עולם"  # real right-to-left text is kept


# --- the order and the content of the two bodies -------------------------------------------------------------------------


def visible_lines(html):
	return scan(html).text


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("kind", ["confirmation", "owner_new", "confirm_link", "export_link", "cancelled"])
def test_html_and_text_carry_the_same_content_in_the_same_order(kind, language):
	built = mail(kind, language)
	text = built.text
	words = STRINGS[language]
	markers = [
		"Acme Studio",
		words["headline"][kind],
		built.body.split("\n")[0].strip(),
		words["label"]["service"],
		words["label"]["when"],
		words["button"]["manage"],
		words["button"]["confirm"],
		words["button"]["export"],
		"hello@example.com",
		"Open Monday to Friday",
	]
	markers = [m for m in markers if m and m in text]
	assert len(markers) >= 3
	html_text = " | ".join(visible_lines(built.html))
	html_positions = [html_text.index(m) for m in markers]
	text_positions = [text.index(m) for m in markers]
	assert html_positions == sorted(html_positions) and text_positions == sorted(text_positions)
	assert [m for _p, m in sorted(zip(html_positions, markers, strict=True))] == markers
	for line in built.body.replace("\r\n", "\n").split("\n"):
		if line.strip() and "http" not in line:
			assert line.strip() in html_text.replace(" | ", " ") or line.strip() in text


def test_the_order_of_the_parts_is_header_headline_text_summary_buttons_policy_footer():
	built = mail("confirmation", "en")
	text = built.text
	order = [
		"Acme Studio",
		"Your booking is confirmed",
		"Hello Anna",
		"Service:",
		"Manage booking:",
		"You can cancel up to",
		"hello@example.com",
	]
	assert [text.index(item) for item in order] == sorted(text.index(item) for item in order)
	html = built.html
	html_order = [
		"Acme Studio</td>",
		"<h1",
		"Hello Anna",
		"Service</td>",
		"Manage booking</a>",
		"reschedule up to",
		"mailto:",
	]
	positions = [html.index(item) for item in html_order]
	assert positions == sorted(positions)


def test_every_text_part_has_a_plain_text_twin_with_the_buttons_as_addresses():
	text = mail("confirmation", "en").text
	assert "Manage booking: https://example.com/book/manage?id=SAMPLE&t=preview" in text
	assert "Cancel booking: https://example.com/book/manage?id=SAMPLE&t=preview&do=cancel" in text
	assert "Reschedule booking: " in text and text.rstrip().endswith("Acme Studio.")
	assert "\n-- \n" in text


# --- the summary, the policy line, the buttons, the footer -----------------------------------------------------------------


def test_the_summary_shows_the_booker_zone_and_the_business_zone_when_they_differ():
	text = mail("confirmation", "en").text
	assert "Date and time: Saturday, 27 February 2027, 08:00 (Europe/London)" in text
	assert "Time in our zone: Saturday, 27 February 2027, 10:00 (Europe/Kyiv)" in text
	assert "Duration: 30 min" in text and "Place: Main street 1" in text


def test_the_summary_has_one_time_when_the_zones_give_the_same_wall_time():
	built = content.build_mail(
		[],
		"owner_new",
		["en"],
		content.text_values("A", "S", "t", "", "B", "Acme"),
		layout.MailContext(
			language="en",
			summary=layout.Summary("S", ("B",), NOW, NOW, "Europe/Kyiv", "Europe/Kyiv", 30),
			own_prefix=PREFIX,
		),
	)
	assert built.text.count("Date and time:") == 1 and "Time in our zone" not in built.text
	same = layout.Summary("S", ("B", "C"), NOW, NOW, "Europe/Athens", "Europe/Kyiv", 0)
	rows = layout._summary_rows(same, "owner_new", "en")
	assert [label for label, _v, _h in rows] == ["Service", "Specialists", "Date and time"]


def test_a_video_link_is_clickable_only_when_it_is_an_https_address_of_the_owner():
	summary = layout.Summary(
		"S", ("B",), NOW, NOW, "UTC", "UTC", 30, "https://meet.example/room", "https://meet.example/room"
	)
	rows = layout._summary_rows(summary, "confirmation", "en")
	assert rows[-1] == ("Place", "https://meet.example/room", "https://meet.example/room")
	plain = layout.Summary(
		"S", ("B",), NOW, NOW, "UTC", "UTC", 30, "http://meet.example/room", "http://meet.example/room"
	)
	assert layout._summary_rows(plain, "confirmation", "en")[-1][2] == ""


@pytest.mark.parametrize(
	("cancel", "move", "language", "expected"),
	[
		(24, 24, "en", "You can cancel or reschedule up to 24 h before the start."),
		(0, 0, "en", "You can cancel or reschedule until the booking starts."),
		(24, 0, "en", "You can cancel up to 24 h before the start and reschedule until the booking starts."),
		(
			2,
			48,
			"uk",
			"Ви можете скасувати запис не пізніше ніж за 2 год до початку і перенести запис не пізніше ніж за 48 год до початку.",
		),
		(6, 6, "ru", "Вы можете отменить или перенести запись не позднее чем за 6 ч до начала."),
	],
)
def test_the_policy_line_comes_from_the_cutoffs_in_the_language(cancel, move, language, expected):
	assert layout.policy_line(language, cancel, move) == expected


def test_no_policy_line_without_cutoffs_and_only_for_the_kinds_that_manage_a_booking():
	assert layout.policy_line("en", None, 5) == ""
	assert "You can cancel" in mail("reminder").text and "You can cancel" not in mail("owner_new").text
	assert "You can cancel" not in mail("cancelled").text and "You can cancel" not in mail("export_link").text


@pytest.mark.parametrize(
	("kind", "buttons"),
	[
		("confirmation", ["Manage booking", "Cancel booking", "Reschedule booking"]),
		("rescheduled", ["Manage booking", "Cancel booking", "Reschedule booking"]),
		("reminder", ["Manage booking", "Cancel booking", "Reschedule booking"]),
		("manage_link", ["Manage booking", "Cancel booking", "Reschedule booking"]),
		("confirm_link", ["Confirm e-mail address"]),
		("export_link", ["Download my data"]),
		("erase_link", ["Confirm deletion"]),
		("cancelled", []),
		("owner_new", []),
		("owner_attention", []),
	],
)
def test_each_kind_has_the_buttons_it_needs(kind, buttons):
	text = mail(kind).text
	found = [
		name
		for name in (
			"Manage booking",
			"Cancel booking",
			"Reschedule booking",
			"Confirm e-mail address",
			"Download my data",
			"Confirm deletion",
		)
		if f"{name}: https" in text
	]
	assert found == buttons


def test_without_a_token_only_the_manage_button_is_offered():
	built = content.build_mail(
		[],
		"reminder",
		["en"],
		content.text_values("A", "S", "t", "", "B", "Acme", "https://example.com/book/manage?id=1"),
		layout.MailContext(
			language="en",
			links=content.build_links(BASE, "book", "1"),
			own_prefix=PREFIX,
		),
	)
	assert "Manage booking: https://example.com/book/manage?id=1" in built.text
	assert "Cancel booking" not in built.text and "Reschedule booking" not in built.text


def test_the_footer_has_the_contact_the_owner_line_and_a_neutral_line_and_no_empty_pieces():
	text = mail("confirmation").text
	assert (
		"hello@example.com\nOpen Monday to Friday\nYou received this e-mail because a booking was made"
		in text
	)
	bare = content.build_mail(
		[],
		"owner_new",
		["en"],
		content.text_values("A", "S", "t", "", "B", ""),
		layout.MailContext(language="en"),
	).text
	assert "@" not in bare and ": ." not in bare
	assert bare.rstrip().endswith("This is a notice from the booking system of .")


def test_the_signature_line_of_the_shipped_text_is_not_repeated_after_the_text():
	built = mail("confirmation")
	assert built.body.rstrip().endswith("Acme Studio")  # the rendered text keeps it (it is the ICS text)
	assert (
		built.text.count("Acme Studio") == 2
	)  # the header and the neutral line, not the text's last paragraph
	assert not re.search(r"Acme Studio\n\nService", built.text)


def test_the_text_of_a_kind_is_still_the_shipped_text_and_the_subject_is_unchanged():
	built = mail("confirmation", "en")
	assert built.subject == "Your booking is confirmed"
	assert "Hello Anna Example," in built.body and "{{" not in built.body + built.text + built.html


# --- the fixed words ----------------------------------------------------------------------------------------------------


def test_the_fixed_words_exist_in_every_language_with_the_same_shape():
	english = STRINGS["en"]
	for language in LANGUAGES:
		words = STRINGS[language]
		assert set(words) == set(english)
		assert set(words["headline"]) == set(KINDS)
		for group in ("button", "label", "neutral"):
			assert set(words[group]) == set(english[group])
		assert len(words["months"]) == 12 and len(words["weekdays"]) == 7
		for key, value in words.items():
			if isinstance(value, str):
				assert value.strip()
				assert set(re.findall(r"\{(\w*)\}", value)) == set(re.findall(r"\{(\w*)\}", english[key])), (
					key
				)


def test_the_date_is_written_in_the_language_of_the_mail():
	instant = datetime(2027, 3, 1, 9, 0, tzinfo=timezone.utc)
	assert (
		layout.format_when(instant, "Europe/Kyiv", "UTC", "uk")
		== "понеділок, 1 березня 2027, 11:00 (Europe/Kyiv)"
	)
	assert (
		layout.format_when(instant, "Europe/Kyiv", "UTC", "ru")
		== "понедельник, 1 марта 2027, 11:00 (Europe/Kyiv)"
	)
	assert (
		layout.format_when(instant, "Europe/Kyiv", "UTC", "en") == "Monday, 1 March 2027, 11:00 (Europe/Kyiv)"
	)
	assert layout.format_when(instant, "Nowhere/Land", "UTC", "en") == "Monday, 1 March 2027, 09:00 (UTC)"


def test_an_unknown_language_falls_back_to_english_words():
	built = content.build_mail(
		[],
		"confirmation",
		["en"],
		content.text_values("A", "S", "t", "", "B", "Acme"),
		layout.MailContext(language="xx"),
	)
	assert "Your booking is confirmed" in built.text


def test_a_brand_colour_reaches_the_buttons_and_the_dark_block_has_the_dark_brand():
	html = mail(brand_colour="#ffff00").html
	tokens = design.apply_brand(design.default_tokens(), "#ffff00")
	assert (
		tokens["light"]["brand"] in html
		and tokens["dark"]["brand"] in html
		and "#ffff00" not in html.split("<style>")[0]
	)


def test_the_preheader_is_hidden_and_names_the_booking():
	html = mail().html
	assert re.search(r'<div style="display:none[^>]*>Consultation, Saturday, 27 February 2027', html)


def test_render_mail_without_a_context_still_gives_the_layout_with_the_text():
	subject, body, html = content.render_mail(
		[], "confirmation", ["en"], content.text_values("A", "S", "t", "", "B", "Acme")
	)
	assert (
		subject == "Your booking is confirmed"
		and "<h1" in html
		and "Hello A," in html
		and body.startswith("Hello A,")
	)


def test_every_declaration_of_the_dark_block_is_important_so_it_beats_the_inline_light_values():
	html = mail().html
	block = html.split("@media (prefers-color-scheme:dark){")[1].split("</style>")[0]
	rules = re.findall(r"\.fb-[a-z0-9-]+\{([^}]*)\}", block)
	assert len(rules) >= 15
	for body in rules:
		for declaration in body.split(";"):
			assert declaration.endswith("!important"), declaration
	used = set(re.findall(r'class="([^"]+)"', html))
	classes = {c for value in used for c in value.split()}
	defined = set(re.findall(r"\.(fb-[a-z0-9-]+)\{", block))
	assert {c for c in classes if c in defined}, "the layout uses the classes of the dark block"
	assert {"fb-bg", "fb-card", "fb-alt", "fb-text", "fb-muted", "fb-btn"} <= defined & classes
