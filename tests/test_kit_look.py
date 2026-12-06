"""FB-1: the booking pages look like the kit site (component tokens with the own values as fallbacks), the fields of the
shop picker are visible, the time zone line is in the page language and shows only when the clocks differ, and the
product page keeps the translation of its description."""

import csv
import re
from datetime import datetime, timezone

import pytest
from jinja2 import Environment, FileSystemLoader
from strings import PACKAGE

from foss_booking.engine.tz import load_zone
from foss_booking.notify import wording

CSS = (PACKAGE / "public" / "css" / "booking.css").read_text(encoding="utf-8")
JS = (PACKAGE / "public" / "js" / "booking.js").read_text(encoding="utf-8")
WINTER = datetime(2027, 1, 15, 12, tzinfo=timezone.utc)
KYIV = load_zone("Europe/Kyiv")


def rule(selector):
	"""The declarations of every rule whose selector list holds `selector`, joined (outside any media query)."""
	bare = re.sub(r"/\*.*?\*/", "", CSS, flags=re.DOTALL)
	bodies = [
		body
		for heads, body in re.findall(r"([^{}]+)\{([^{}]*)\}", bare)
		if selector in [head.strip() for head in heads.split(",")]
	]
	assert bodies, selector
	return "\n".join(bodies)


# --- the zone words ----------------------------------------------------------------------------------------------


def test_a_zone_is_named_in_the_language_of_the_page_without_the_offset():
	assert wording.zone_place(KYIV, WINTER, "en") == "Kyiv"
	assert wording.zone_place(KYIV, WINTER, "uk") == "Київ"
	assert wording.zone_place(KYIV, WINTER, "ru") == "Киев"
	assert wording.zone_place(KYIV, WINTER, "uk", after=True) == "Києвом"  # Час за Києвом
	assert wording.zone_place(KYIV, WINTER, "ru", after=True) == "Киеву"  # Время по Киеву
	assert wording.zone_place(KYIV, WINTER, "en", after=True) == "Kyiv"  # Time in Kyiv
	assert (
		wording.zone_place(load_zone("Europe/Kiev"), WINTER, "uk") == "Київ"
	)  # the old name of the same zone
	assert wording.zone_place(load_zone("America/New_York"), WINTER, "ru", after=True) == "Нью-Йорку"


def test_a_city_without_a_word_in_uk_or_ru_is_named_by_its_offset_never_by_an_english_word():
	unknown = load_zone("Asia/Thimphu")
	assert wording.zone_place(unknown, WINTER, "uk") == wording.zone_place(unknown, WINTER, "ru") == "UTC+6"
	assert wording.zone_place(unknown, WINTER, "ru", after=True) == "UTC+6"
	assert wording.zone_place(unknown, WINTER, "en") == "Thimphu"
	assert wording.zone_label(unknown, WINTER, "uk") == "UTC+6"
	assert wording.zone_label(unknown, WINTER, "en") == "Thimphu, UTC+6"
	assert wording.zone_place(load_zone("Etc/GMT+5"), WINTER, "uk") == "UTC-5"
	assert wording.zone_place(load_zone("UTC"), WINTER, "ru") == "UTC"


def test_the_label_keeps_the_offset_and_the_language_is_the_only_change():
	assert (
		wording.zone_label(KYIV, WINTER) == "Kyiv, UTC+2"
	)  # the default is as it always was (reports, the zone select)
	assert wording.zone_label(KYIV, WINTER, "uk") == "Київ, UTC+2"
	assert wording.zone_label(KYIV, WINTER, "ru") == "Киев, UTC+2"
	assert wording.zone_label(load_zone("Asia/Kolkata"), WINTER, "uk") == "Колката, UTC+5:30"
	assert wording.zone_label(load_zone("Europe/London"), WINTER, "ru") == "Лондон, UTC+0"


def test_the_mail_time_names_the_zone_in_the_language_of_the_mail():
	for language, label in (("uk", "Київ"), ("ru", "Киев"), ("en", "Kyiv")):
		text = wording.format_when(WINTER, "Europe/Kyiv", "UTC", language)
		assert text.endswith(f"14:00 ({label}, UTC+2)"), text


def test_every_city_has_both_forms_in_cyrillic():
	assert len(wording.CITIES) >= 40
	for city, names in wording.CITIES.items():
		assert len(names) == 4, city
		for name in names:
			assert re.fullmatch(r"[А-Яа-яІіЇїЄєҐґЁё' -]+", name), (city, name)


# --- the zone line of the pages ----------------------------------------------------------------------------------


def _env(language):
	rows = {}
	if language != "en":
		with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
			rows = {row[0]: row[1] for row in csv.reader(handle) if len(row) > 1}
	env = Environment(
		loader=FileSystemLoader(str(PACKAGE / "templates")),
		autoescape=True,
		trim_blocks=True,
		lstrip_blocks=True,
	)
	env.globals["_"] = lambda text: rows.get(text, text)
	return env


def _rental(language, after):
	context = {
		"slug": "crane",
		"title": "Crane",
		"desc_head": "",
		"desc_rest": "",
		"from_text": "",
		"action": "/book/crane",
		"zone": "Europe/Kyiv",
		"zone_after": after,
		"rental": {"fields": {}, "times": ["08:00"], "error": "", "lines": [], "free": None},
		"choose_resource": False,
		"resources": [],
		"resource": "",
		"errors": {},
		"questions": [],
		"consent": {"required": False},
		"form": {},
		"filter_state": {},
		"post_state": {},
	}
	return (
		_env(language)
		.get_template("booking/rental.html")
		.render(
			result=None,
			s=context,
			page={},
			lang=language,
			embed=False,
			route="book",
			origins=[],
			i18n_json="{}",
		)
	)


@pytest.mark.parametrize(
	("language", "after", "line"),
	[("uk", "Києвом", "Час за Києвом"), ("ru", "Киеву", "Время по Киеву"), ("en", "Kyiv", "Time in Kyiv")],
)
def test_the_rental_page_has_one_short_zone_note_in_the_page_language_and_no_offset(language, after, line):
	html = _rental(language, after)
	note = re.search(r'<p class="fb-zone" data-fb-zone-note="([^"]*)">([^<]*)</p>', html)
	assert note and note.group(1) == "Europe/Kyiv" and note.group(2) == line
	assert "UTC" not in html and not re.search(
		r"Kyiv, ", html
	)  # neither the offset nor the English city line
	assert html.count("data-fb-zone-note") == 1


def _picker(language, zone_after, business):
	context = {
		"slug": "haircut",
		"resource": "",
		"lang": language,
		"form": "fb-book",
		"month": "2027-03",
		"month_label": "March 2027",
		"previous": "",
		"next": "",
		"weekdays": ["Mo"],
		"weeks": [],
		"day": "",
		"day_label": "",
		"slots": [],
		"has_slots": False,
		"next_free": None,
		"zone": "America/New_York",
		"zone_label": "New York, UTC-5",
		"zone_after": zone_after,
		"business_zone_name": business,
		"post": None,
	}
	return _env(language).get_template("booking/_picker.html").render(p=context)


def test_the_picker_shows_the_zone_line_only_when_the_visitor_zone_differs():
	same = _picker("uk", "", "")
	assert 'class="fb-zone"' not in same
	different = _picker("uk", "Нью-Йорком", "Київ")
	line = re.search(r'<p class="fb-zone">([^<]*)</p>', different).group(1)
	assert line == "Час показано за Нью-Йорком. Часовий пояс бізнесу: Київ."
	assert "UTC" not in line
	line = re.search(r'<p class="fb-zone">([^<]*)</p>', _picker("ru", "Нью-Йорку", "Киев")).group(1)
	assert line == "Время показано по Нью-Йорку. Часовой пояс бизнеса: Киев."


def test_the_note_of_the_rental_page_shows_only_when_the_browser_clock_differs():
	assert re.search(
		r"\.fb-js \.fb-shell \[data-fb-zone-note\]:not\(\.is-different\)[^{]*\{[^}]*display: none", CSS
	)
	script = JS[JS.index("function sameClock") : JS.index("/* --- the booking form")]
	assert "!sameClock(mine, business)" in script and 'note.classList.add("is-different")' in script
	assert (
		"resolvedOptions().timeZone" in script
		and "timeZone: first" in script
		and "timeZone: second" in script
	)
	assert "return true;  // a zone this browser does not know" in script  # unknown: no note
	assert "zoneNotes();" in JS


def test_the_old_permanent_zone_words_are_gone():
	rows = {}
	for language in ("uk", "ru"):
		with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
			rows[language] = {row[0]: row[1] for row in csv.reader(handle) if len(row) > 1}
		assert "Times are in {0}. Choose the start and the end." not in rows[language]
		assert rows[language]["Time in {0}"] in ("Час за {0}", "Время по {0}")
	assert "zone_text" not in (PACKAGE / "templates" / "booking" / "rental.html").read_text(encoding="utf-8")


# --- the look of the kit -----------------------------------------------------------------------------------------


def test_the_components_take_the_component_tokens_of_the_kit_with_their_own_values_as_fallbacks():
	card = rule(".fb-shell .fb-card")
	assert "var(--wk-card-bg, var(--fb-surface-alt))" in card
	assert "var(--wk-card-border, 1px solid var(--fb-border))" in card
	assert "box-shadow: var(--wk-card-shadow, none)" in card
	button = rule(".fb-shell .fb-btn")
	assert "var(--fb-radius-btn)" in button and "var(--fb-border-w) solid var(--wk-color-primary," in button
	assert (
		"color: var(--wk-color-primary, var(--fb-text))" in button
	)  # the kit's secondary button; filled is .fb-primary
	assert "background: var(--fb-brand)" in rule(".fb-shell .fb-primary")
	root = rule(".fb-shell")
	assert (
		"--fb-radius-btn: var(--wk-button-radius," in root
		and "--fb-border-w: var(--wk-border-width, 1px)" in root
	)
	assert (
		"--fb-focus: var(--wk-color-accent," in root and "--fb-scale: var(--wk-heading-scale, 1.1447)" in root
	)
	fields = rule(".fb-shell select")
	assert "var(--wk-color-border, var(--fb-muted))" in fields and "var(--wk-radius-sm," in fields
	assert "var(--fb-focus)" in rule(".fb-shell :focus-visible")


def test_the_h1_is_the_kit_size_and_the_card_titles_are_not_underlined():
	h1 = rule(".fb-shell h1")
	assert "calc(1rem * var(--fb-scale) * var(--fb-scale) * var(--fb-scale))" in h1  # the formula of wk.css
	assert round(1.1447**3, 2) == 1.5  # today's 1.5rem without the kit
	assert "text-decoration: none" in rule(".fb-shell .fb-card h2 a")
	assert "underline" in rule(".fb-shell .fb-card h2 a:hover")


def test_every_kit_variable_has_a_fallback_so_the_embed_looks_as_before():
	for use in re.findall(r"var\(--wk-[a-z0-9-]+(?:,[^;{}]*)?\)", CSS):
		assert "," in use or use.startswith("var(--wk-card"), use  # a bare kit variable would break the embed


def test_the_fields_of_the_shop_picker_have_a_border_a_ground_a_focus_and_the_native_arrow():
	fields = rule(".fb-rental-picker .form-control")
	assert re.search(r"border: var\(--wk-border-width, 1px\) solid var\(--wk-color-border", fields)
	assert "background-color: var(--wk-color-bg" in fields and "min-height: 2.75rem" in fields
	assert "appearance: auto" in rule(".fb-rental-picker select.form-control")
	assert "outline:" in rule(".fb-rental-picker .form-control:focus")


def test_the_picker_of_the_product_page_loads_the_stylesheet_before_its_form():
	from foss_booking import shop_logic

	html = shop_logic.picker_html(
		"CRANE", ["08:00"], dict.fromkeys(("help", "start", "end", "date", "time", "button", "failed"), "x")
	)
	link = '<link rel="stylesheet" href="/assets/foss_booking/css/booking.css">'
	assert html.index(link) < html.index("data-fb-rental-picker")


# --- the description of the product page -------------------------------------------------------------------------


def test_the_product_page_translates_its_own_text_before_the_picker_goes_in_front():
	source = (PACKAGE / "shop.py").read_text(encoding="utf-8")
	body = source[source.index("def product_page") : source.index("HIDE_PAY")]
	assert "doc.web_long_description = picker + (_(text) if text else" in body
	assert (
		"picker + (own" not in body
	)  # Webshop prints _(web_long_description): the whole string would match nothing
