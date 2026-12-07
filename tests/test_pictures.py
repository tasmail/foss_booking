"""FB-3: pictures of services, resources and demo data. The fallback chain and the safety of the address (pure), the
golden HTML of the list, the service page (with the resource choice) and the booking summary with and without pictures,
the stylesheet, the page script, the demo plan and its illustrations, and the removal of the demo files by the registry.
Set UPDATE_GOLDEN=1 to rewrite the golden files after a wanted change."""

import csv
import hashlib
import os
import re
import struct
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader
from strings import PACKAGE

from foss_booking import demo, demo_rentals
from foss_booking.engine.tz import load_zone
from foss_booking.notify.wording import zone_label
from foss_booking.pages import logic

GOLDEN = Path(__file__).parent / "golden" / "pages" / "unit"
IMAGES = PACKAGE / "public" / "images" / "demo"
CSS = (PACKAGE / "public" / "css" / "booking.css").read_text(encoding="utf-8")
SERVICE_PICTURES = ("service-consultation", "service-haircut", "service-workshop")
AVATARS = ("avatar-olena-kovalenko", "avatar-andriy-shevchenko", "avatar-maria-bondar")


# --- the address: only a public file, safe in an attribute -------------------------------------------------------------


def test_a_public_file_is_the_only_address_a_page_will_show():
	assert logic.public_image("/files/haircut.png") == "/files/haircut.png"
	assert logic.public_image("  /files/haircut.png ") == "/files/haircut.png"
	assert (
		logic.public_image("/files/my photo.png") == "/files/my%20photo.png"
	)  # a space is quoted, not refused
	assert logic.public_image("/files/a%20b.png") == "/files/a%20b.png"  # an encoded one is not encoded twice
	assert (
		logic.public_image("/files/photo..1.png") == "/files/photo..1.png"
	)  # two dots in a name are no path step
	for bad in (
		None,
		"",
		"/private/files/secret.png",  # a private file: a guest cannot open it, the page must not name it
		"https://elsewhere.example/x.png",
		"//elsewhere.example/x.png",
		"/files//elsewhere.example/x.png",
		"javascript:alert(1)",
		"data:image/svg+xml;base64,AAAA",
		"/assets/frappe/x.png",
		"/files/../private/files/secret.png",
		"/files/a/../../private/files/secret.png",
		"/files/..",
		"/files/%2e%2e/private/files/secret.png",
		"/files/%2E%2E/private/files/secret.png",
		'/files/x.png" onerror="alert(1)',
		"/files/x.png' onerror='alert(1)",
		"/files/<script>.png",
		"/files/x.png?token=1",
		"/files/x.png#frag",
		"/files/x\\y.png",
		"/files/x\ny.png",
		"/files/" + "a" * 300,
	):
		assert logic.public_image(bad) == "", bad


def test_the_fallback_chain_is_own_picture_then_the_item_then_none():
	asked = []

	def item(value):
		def read():
			asked.append(value)
			return value

		return read

	assert logic.picture("/files/own.png", item("/files/item.png")) == "/files/own.png"
	assert asked == []  # the Item is not even read when the service has a picture
	assert logic.picture("", item("/files/item.png")) == "/files/item.png"
	assert logic.picture(None, item("/files/item.png")) == "/files/item.png"
	assert (
		logic.picture("/private/files/own.png", item("/files/item.png")) == "/files/item.png"
	)  # a bad own one
	assert logic.picture("", item(None)) == ""
	assert (
		logic.picture("", item("/private/files/item.png")) == ""
	)  # the Item's picture is held to the same rule
	assert logic.picture(None, lambda: None) == ""


def test_a_service_page_asks_the_item_only_for_a_service_that_has_one_and_never_for_a_rental():
	text = (PACKAGE / "pages" / "service.py").read_text(encoding="utf-8")
	body = text[text.index("def offer_picture") : text.index("def resource_photo")]
	assert (
		'logic.picture(event.get("image"), lambda: item and frappe.db.get_value("Item", item, "image"))'
		in body
	)
	assert '"image": offer_picture(event)' in text[text.index("def _service_row") :]
	listing = text[text.index("def services(lang)") : text.index("def get_event")]
	assert (
		'"booking_mode": ["!=", "Rental"]' in listing
	)  # a rental Offer has no public page, so no public picture
	render = (PACKAGE / "pages" / "render.py").read_text(encoding="utf-8")
	assert '"image": service.offer_picture(event)' in render


def test_the_resource_photo_is_read_through_the_same_rule_for_the_choice_and_the_summary():
	text = (PACKAGE / "pages" / "service.py").read_text(encoding="utf-8")
	assert 'logic.public_image(frappe.get_cached_doc("Booking Resource", name).get("photo"))' in text
	assert '"photo": resource_photo(row.resource)' in text[text.index("def resources(") :]
	view = text[text.index("def booking_view") :]
	assert '"photo": resource_photo(name)' in view and '"people": people' in view
	assert '"resource_names": [person["title"] for person in people]' in view  # the names stay as they were


# --- the pages -----------------------------------------------------------------------------------------------------------


def env(language):
	rows = {}
	if language != "en":
		with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
			rows = {row[0]: row[1] for row in csv.reader(handle) if len(row) > 1}
	environment = Environment(
		loader=FileSystemLoader(str(PACKAGE / "templates")),
		autoescape=True,
		trim_blocks=True,
		lstrip_blocks=True,
	)
	environment.globals["_"] = lambda text: rows.get(text, text)
	return environment


TITLES = {
	"uk": {
		"haircut": "Стрижка",
		"consultation": "Консультація",
		"olena": "Олена Коваленко",
		"andriy": "Андрій Шевченко",
	},
	"en": {
		"haircut": "Haircut",
		"consultation": "Consultation",
		"olena": "Olena Kovalenko",
		"andriy": "Andriy Shevchenko",
	},
}


def base(language):
	return {
		"lang": language,
		"embed": False,
		"route": "/book",
		"origins": [],
		"i18n_json": "{}",
		"page": {"route": "/book", "lang": language, "embed": False, "notice": "", "error": ""},
	}


def list_page(language, pictures):
	names = TITLES[language]
	rows = [
		{
			"slug": "haircut",
			"title": names["haircut"],
			"image": "/files/service-haircut.png" if pictures else "",
			"description": "",
			"duration": "45 min",
			"price": "450 UAH",
			"href": f"/book/haircut?lang={language}",
		},
		{
			"slug": "consultation",
			"title": names["consultation"],
			"image": "",
			"description": "",
			"duration": "30 min",
			"price": "",
			"href": f"/book/consultation?lang={language}",
		},
	]
	return env(language).get_template("booking/list.html").render(**base(language), services=rows)


def kyiv(language):
	"""The label of the zone the pages build (`wording.zone_label`): in the language of the page."""
	return zone_label(load_zone("Europe/Kyiv"), datetime(2027, 1, 15, tzinfo=timezone.utc), language)


def picker(language):
	return {
		"slug": "haircut",
		"resource": "olena-kovalenko",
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
		"zone": "Europe/Kyiv",
		"zone_label": kyiv(language),
		"zone_after": "",
		"business_zone_name": "",
		"post": None,
	}


def service_page(language, pictures, image=True):
	names = TITLES[language]
	people = [
		{
			"slug": "olena-kovalenko",
			"title": names["olena"],
			"photo": "/files/avatar-olena-kovalenko.png" if pictures else "",
		},
		{
			"slug": "andriy-shevchenko",
			"title": names["andriy"],
			"photo": "/files/avatar-andriy-shevchenko.png" if pictures else "",
		},
	]
	s = {
		"title": names["haircut"],
		"image": "/files/service-haircut.png" if pictures and image else "",
		"description": "",
		"duration": "45 min",
		"price": "450 UAH",
		"action": "/book/haircut",
		"choose_resource": True,
		"resources": people,
		"resource": "olena-kovalenko",
		"team": "",
		"zones": [("Europe/Kyiv", kyiv(language))],
		"zones_all": True,
		"zones_href": "",
		"desc_head": "",
		"desc_rest": "",
		"errors": {},
		"questions": [],
		"consent": {"required": False},
		"form": {},
		"filter_state": {"lang": language},
		"post_state": {"slug": "haircut"},
	}
	context = {**base(language), "s": s, "p": picker(language), "result": None}
	return env(language).get_template("booking/service.html").render(**context)


def summary(language, pictures):
	names = TITLES[language]
	people = [
		{"title": names["olena"], "photo": "/files/avatar-olena-kovalenko.png" if pictures else ""},
		{"title": names["andriy"], "photo": ""},
	]
	view = {
		"service": names["haircut"],
		"resource_names": [p["title"] for p in people],
		"people": people,
		"rental": False,
		"until": "",
		"when": "Mon 7 Dec, 10:00",
		"when_business": "",
		"duration": "45 min",
		"number": "",
		"place": "",
		"badge": "ok",
		"status_text": "Confirmed",
	}
	macro = env(language).from_string(
		'{% from "booking/_macros.html" import summary %}{{ summary(view, page) }}'
	)
	return macro.render(view=view, page=base(language)["page"])


CASES = {
	"list-with-pictures": lambda lang: list_page(lang, True),
	"list-without-pictures": lambda lang: list_page(lang, False),
	"service-with-pictures": lambda lang: service_page(lang, True),
	"service-without-pictures": lambda lang: service_page(lang, False),
	"summary-with-pictures": lambda lang: summary(lang, True),
	"summary-without-pictures": lambda lang: summary(lang, False),
}


@pytest.mark.parametrize("language", ["uk", "en"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_the_golden_html_of_the_pages_with_and_without_pictures(case, language):
	text = CASES[case](language)
	path = GOLDEN / f"{case}.{language}.html"
	if os.environ.get("UPDATE_GOLDEN"):
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(text, encoding="utf-8")
	assert text == path.read_text(encoding="utf-8")


def images(html):
	return re.findall(r"<img [^>]*>", html)


def test_a_card_has_a_picture_only_for_a_service_that_has_one_and_it_is_sized_lazy_and_named():
	cards = list_page("uk", True).split('<li class="fb-card">')[1:]
	assert len(cards) == 2
	first = images(cards[0])
	assert len(first) == 1 and images(cards[1]) == []  # no placeholder, no empty box
	tag = first[0]
	assert 'src="/files/service-haircut.png"' in tag and 'alt="Стрижка"' in tag
	assert 'width="800" height="600"' in tag and 'loading="lazy"' in tag and 'decoding="async"' in tag
	assert images(list_page("uk", False)) == []


def test_the_service_page_shows_the_picture_beside_the_title_and_not_lazy_because_it_is_the_first_screen():
	html = service_page("en", True)
	hero = images(html.split('class="fb-head fb-head-pic"')[1].split("<h1>")[0])
	assert len(hero) == 1 and 'alt="Haircut"' in hero[0] and "loading" not in hero[0]
	assert 'width="800" height="600"' in hero[0]
	plain = service_page("en", True, image=False)
	assert 'class="fb-head"' in plain and "fb-head-pic" not in plain and "service-haircut" not in plain


def test_the_resources_are_radio_cards_with_avatars_when_a_photo_exists_else_the_select_as_before():
	html = service_page("uk", True)
	assert (
		'name="resource"' in html
		and html.count('type="radio"') == 2
		and '<select id="fb-resource"' not in html
	)
	assert '<input type="radio" name="resource" value="olena-kovalenko" data-fb-refresh checked>' in html
	assert '<input type="radio" name="resource" value="andriy-shevchenko" data-fb-refresh>' in html
	assert "<legend>Ресурс</legend>" in html
	avatars = [tag for tag in images(html) if "fb-avatar" in tag]
	assert (
		len(avatars) == 2 and 'alt="Олена Коваленко"' in avatars[0] and 'alt="Андрій Шевченко"' in avatars[1]
	)
	assert all('width="96" height="96"' in tag and 'loading="lazy"' in tag for tag in avatars)
	plain = service_page("uk", False)
	assert (
		'<select id="fb-resource" name="resource" data-fb-refresh>' in plain and 'type="radio"' not in plain
	)
	assert '<option value="olena-kovalenko" selected>Олена Коваленко</option>' in plain


def test_a_resource_without_a_photo_next_to_one_with_a_photo_is_still_a_card_with_no_empty_picture():
	people = [{"slug": "a", "title": "A", "photo": "/files/a.png"}, {"slug": "b", "title": "B", "photo": ""}]
	s = {"resources": people, "choose_resource": True, "resource": "b", "title": "T", "image": ""}
	template = env("en").get_template("booking/service.html")
	html = template.render(
		**base("en"),
		s={
			**s,
			"errors": {},
			"questions": [],
			"consent": {"required": False},
			"form": {},
			"zones": [],
			"zones_all": True,
			"filter_state": {},
			"post_state": {},
			"action": "/book/t",
			"team": "",
			"zones_href": "",
			"desc_head": "",
			"desc_rest": "",
			"duration": "",
			"price": "",
		},
		p=picker("en"),
		result=None,
	)
	assert html.count('type="radio"') == 2 and html.count("fb-avatar") == 1
	assert '<input type="radio" name="resource" value="b" data-fb-refresh checked><span>B</span>' in html


def test_the_summary_shows_the_avatar_by_the_name_only_when_a_photo_exists():
	html = summary("uk", True)
	assert '<ul class="fb-people">' in html and html.count('class="fb-person"') == 2
	assert html.count("<img") == 1 and 'alt="Олена Коваленко"' in html and 'width="64" height="64"' in html
	assert "<span>Андрій Шевченко</span>" in html
	plain = summary("uk", False)
	assert "<img" not in plain and "fb-people" not in plain and "Олена Коваленко, Андрій Шевченко" in plain
	done = env("en").from_string(
		'{% from "booking/_macros.html" import summary %}{{ summary(view, page) }}'
	)  # the page after the form post has no `people`
	assert "fb-people" not in done.render(
		view={
			"service": "S",
			"resource_names": [],
			"when": "",
			"duration": "",
			"badge": "ok",
			"status_text": "",
		},
		page={},
	)


def test_a_title_or_an_address_cannot_break_out_of_the_attribute():
	hostile = '"><script>alert(1)</script>'
	rows = [
		{
			"slug": "x",
			"title": hostile,
			"image": '/files/x.png" onerror="alert(1)',
			"description": "",
			"duration": "",
			"price": "",
			"href": "/book/x",
		}
	]
	html = env("en").get_template("booking/list.html").render(**base("en"), services=rows)
	assert "<script>" not in html and "&lt;script&gt;" in html
	tag = images(html)[0]
	assert 'onerror="' not in tag and "&#34;" in tag  # escaped: one attribute, nothing else
	assert (
		logic.public_image('/files/x.png" onerror="alert(1)') == ""
	)  # and the page code never lets it through


# --- the stylesheet and the script ---------------------------------------------------------------------------------------


def rule(selector):
	match = re.search(re.escape(selector) + r" \{([^}]*)\}", CSS)
	assert match, selector
	return match.group(1)


def test_a_picture_keeps_its_shape_before_it_loads_and_is_cropped_never_stretched():
	pic = rule(".fb-shell .fb-pic")
	assert "aspect-ratio: 4 / 3" in pic and "object-fit: cover" in pic and "width: 100%" in pic
	assert "height: auto" in pic and "display: block" in pic
	avatar = rule(".fb-shell .fb-avatar")
	assert "width: 3rem" in avatar and "height: 3rem" in avatar and "border-radius: 50%" in avatar
	assert (
		"object-fit: cover" in avatar and "flex: none" in avatar
	)  # a fixed box: nothing shifts when it loads
	assert "width: 2rem" in rule(".fb-shell .fb-person .fb-avatar")


def test_the_picture_styles_use_the_kit_tokens_with_fallbacks_and_stay_under_the_booking_root():
	block = CSS[CSS.index("/* pictures:") : CSS.index("/* buttons */")]
	assert ".fb-pic" in block and ".fb-avatar" in block and ".fb-pick" in block
	for use in re.findall(r"var\(--wk-[a-z0-9-]+(?:,[^;{}]*)?\)", block):
		assert "," in use, use
	for selector in re.findall(r"^([^\s@/}][^{]*)\{", block, flags=re.MULTILINE):
		assert all(part.strip().startswith(".fb-shell") for part in selector.split(",")), selector
	assert "var(--wk-color-border, var(--fb-muted))" in rule(".fb-shell .fb-pick")


def test_a_resource_card_breaks_a_name_between_words_not_inside_a_word():
	"""`label` breaks anywhere; the card is a flex label, so without its own rule and a wide enough track a name such as
	Andriy Shevchenko lost its last letter to the next line."""
	assert "overflow-wrap: break-word" in rule(".fb-shell .fb-pick")
	assert "minmax(min(100%, 16rem), 1fr)" in rule(".fb-shell .fb-choice-list")
	assert "min-width: 0" in rule(".fb-shell .fb-pick span")  # one very long word may not widen the card


def test_the_picture_row_is_one_column_on_a_phone_and_two_from_forty_rem():
	assert "grid-template-columns: minmax(0, 1fr)" in rule(".fb-shell .fb-head-pic")
	wide = CSS[CSS.index("@media (min-width: 40rem) {\n\t.fb-shell .fb-head-pic") :].split("\n}\n")[0]
	assert "minmax(0, 16rem) minmax(0, 1fr)" in wide


def test_the_script_reads_the_checked_radio_as_the_chosen_resource():
	script = (PACKAGE / "public" / "js" / "booking.js").read_text(encoding="utf-8")
	assert 'filter.querySelector("select[name=resource], input[name=resource]:checked")' in script
	assert (
		'event.target.hasAttribute("data-fb-refresh")' in script
	)  # a radio fires the same `change` as the select


# --- the doctypes ----------------------------------------------------------------------------------------------------------


def test_the_offer_has_an_attach_image_field_after_the_colour_and_a_new_modified_stamp():
	import json

	meta = json.loads(
		(PACKAGE / "online_booking/doctype/booking_offer/booking_offer.json").read_text(encoding="utf-8")
	)
	field = next(f for f in meta["fields"] if f["fieldname"] == "image")
	assert field["fieldtype"] == "Attach Image" and field["label"] == "Picture"
	order = meta["field_order"]
	assert order.index("color") < order.index("image") < order.index("description")
	assert meta["modified"] > "2026-12-05 12:00:00.000000"  # Frappe syncs a DocType only when this moves on
	resource = json.loads(
		(PACKAGE / "online_booking/doctype/booking_resource/booking_resource.json").read_text(
			encoding="utf-8"
		)
	)
	assert next(f for f in resource["fields"] if f["fieldname"] == "photo")["fieldtype"] == "Attach Image"
	patches = (PACKAGE / "patches.txt").read_text(encoding="utf-8")
	assert "image" not in patches  # a new field only: no data patch


# --- the demo --------------------------------------------------------------------------------------------------------------


def plan(language):
	return demo.demo_plan(language, date(2026, 12, 4))


@pytest.mark.parametrize("language", ["uk", "ru", "en"])
def test_every_demo_service_and_person_has_a_picture_and_the_title_the_alt_text_uses_follows_the_language(
	language,
):
	result = plan(language)
	assert result["pictures"] == dict(zip(demo.SERVICES, SERVICE_PICTURES, strict=True))
	assert [p["picture"] for p in result["resources"]] == list(AVATARS)
	titles = {p["slug"]: p["title"] for p in result["resources"]}
	assert titles["olena-kovalenko"] == dict(demo.RESOURCES)["olena-kovalenko"][language]
	assert (
		result["texts"]["haircut"][0] == demo.TEXTS[language]["haircut"][0]
	)  # the alt is this title, rendered


def test_the_pictures_are_the_same_in_every_language_only_the_names_differ():
	one = [p["picture"] for p in plan("uk")["resources"]]
	assert one == [p["picture"] for p in plan("en")["resources"]]
	assert plan("uk")["resources"][0]["title"] != plan("en")["resources"][0]["title"]


def test_each_illustration_is_an_svg_source_with_no_text_and_a_png_of_the_size_the_page_expects():
	seen = set()
	for name in SERVICE_PICTURES + AVATARS:
		root = ET.parse(IMAGES / f"{name}.svg").getroot()
		tags = {element.tag.split("}")[-1] for element in root.iter()}
		assert not tags & {"text", "image", "script", "style", "a", "foreignObject", "tspan"}, name
		assert not [a for e in root.iter() for a in e.attrib if a.startswith("on") or a.endswith("href")], (
			name
		)
		head = (IMAGES / f"{name}.png").read_bytes()[:24]
		width, height = struct.unpack(">II", head[16:24])
		assert head[:8] == b"\x89PNG\r\n\x1a\n"
		assert (width, height) == ((800, 600) if name.startswith("service") else (320, 320)), name
		digest = hashlib.sha256((IMAGES / f"{name}.png").read_bytes()).hexdigest()
		assert digest not in seen  # six different drawings
		seen.add(digest)


def test_the_demo_attaches_the_pictures_as_registered_public_files(frappe, monkeypatch):
	made = []

	class Doc:
		def __init__(self, doctype, values):
			self.doctype, self.values, self.name = doctype, values, f"{doctype}-{len(made)}"
			self.file_url = "/files/" + values.get("file_name", "")

		def __getattr__(self, name):
			return self.__dict__["values"].get(name)

	def insert(reg, doctype, **values):
		made.append((doctype, values))
		return Doc(doctype, values)

	frappe.values[("Booking Settings", "Booking Settings", "business_time_zone")] = "Europe/Kyiv"
	monkeypatch.setattr(demo, "_insert", insert)
	monkeypatch.setattr(demo, "_bookings", lambda *args: None)
	monkeypatch.setattr(demo_rentals, "picture", lambda reg, key: f"/files/{key}.png")
	demo._make_all({"names": {}}, plan("uk"), "", None)
	offers = {v["slug"]: v for kind, v in made if kind == "Booking Offer"}
	people = {v["slug"]: v for kind, v in made if kind == "Booking Resource"}
	assert {slug: v["image"] for slug, v in offers.items()} == {
		key: f"/files/service-{key}.png" for key in demo.SERVICES
	}
	assert {slug: v["photo"] for slug, v in people.items()} == {
		slug: f"/files/avatar-{slug}.png" for slug, _names in demo.RESOURCES
	}
	assert offers["haircut"]["title"] == "Стрижка"  # the alt text of its picture on the page is this title


def test_the_picture_helper_makes_a_public_file_of_the_app_image_by_name(monkeypatch, tmp_path):
	import foss_booking.demo_rentals as module

	(tmp_path / "avatar-maria-bondar.png").write_bytes(b"PNG")
	monkeypatch.setattr(
		module.frappe, "get_app_path", lambda app, *parts: str(tmp_path / parts[-1]), raising=False
	)
	made = []

	def insert(reg, doctype, **values):
		made.append((doctype, values))
		return type("File", (), {"file_url": "/files/" + values["file_name"]})()

	monkeypatch.setattr(demo, "_insert", insert)
	assert module.picture({"names": {}}, "avatar-maria-bondar") == "/files/avatar-maria-bondar.png"
	assert made == [("File", {"file_name": "avatar-maria-bondar.png", "content": b"PNG", "is_private": 0})]


class Db:
	"""Just enough of `frappe.db` for the removal: what exists, what was detached, what was deleted, in order."""

	def __init__(self, log):
		self.log = log

	def exists(self, doctype, name=None):
		return True

	def set_value(self, doctype, filters, values, update_modified=True):
		self.log.append(("detach", filters["attached_to_doctype"], tuple(filters["attached_to_name"][1])))

	def savepoint(self, name):
		pass

	def delete(self, doctype, filters):
		pass

	def commit(self):
		pass


def test_the_removal_deletes_the_registered_files_and_never_a_real_one(frappe, monkeypatch):
	log = []
	monkeypatch.setattr(frappe, "db", Db(log))
	monkeypatch.setattr(
		frappe, "delete_doc", lambda doctype, name, **kw: log.append(("delete", doctype, name)), raising=False
	)
	monkeypatch.setattr(frappe, "local", type("Local", (), {"message_log": []})())
	reg = {
		"started": "2026-12-06 10:00:00",
		"names": {
			"Booking Offer": ["haircut"],
			"Booking Resource": ["olena"],
			"File": ["demo-file-1", "demo-file-2"],
		},
	}
	demo._remove(reg)
	deleted = [row[1:] for row in log if row[0] == "delete"]
	assert ("File", "demo-file-1") in deleted and ("File", "demo-file-2") in deleted
	assert [name for kind, name in deleted if kind == "File"] == [
		"demo-file-1",
		"demo-file-2",
	]  # only the registry's
	detached = [row for row in log if row[0] == "detach"]
	assert ("detach", "Booking Offer", ("haircut",)) in detached
	assert ("detach", "Booking Resource", ("olena",)) in detached
	first_delete = next(i for i, row in enumerate(log) if row[0] == "delete")
	assert all(
		log.index(row) < first_delete for row in detached
	)  # a real file is let go before anything is deleted
	assert log.index(("delete", "Booking Offer", "haircut")) < log.index(("delete", "File", "demo-file-1"))
	assert log.index(("delete", "Booking Resource", "olena")) < log.index(("delete", "File", "demo-file-1"))


def test_a_file_older_than_the_demo_that_the_picture_of_a_service_or_a_person_pulled_in_is_detached(
	frappe, monkeypatch
):
	calls = []

	class Recorder:
		def set_value(self, doctype, filters, values, update_modified=True):
			calls.append((doctype, filters, values))

	monkeypatch.setattr(frappe, "db", Recorder())
	demo._detach_real_files(
		{"started": "2026-12-06 10:00:00", "names": {"Booking Offer": ["a"], "Booking Resource": ["b", "c"]}}
	)
	assert [(c[1]["attached_to_doctype"], c[1]["attached_to_name"]) for c in calls] == [
		("Booking Offer", ["in", ["a"]]),
		("Booking Resource", ["in", ["b", "c"]]),
	]
	assert all(c[1]["creation"] == ["<", "2026-12-06 10:00:00"] for c in calls)
	assert all(c[2]["attached_to_name"] is None and c[2]["attached_to_doctype"] is None for c in calls)
