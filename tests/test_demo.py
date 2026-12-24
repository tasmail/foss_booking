"""M5: the pure part of the demo data: a believable plan, the same for the same week, with no overlaps, no test strings
and nothing outside the working hours of the people it names."""

import re
import types
from datetime import date, timedelta

import pytest

from foss_booking import demo
from foss_booking.rules import WEEKDAYS, check_slug

TODAY = date(2026, 12, 4)  # a Friday


def plan(language="en", today=TODAY):
	return demo.demo_plan(language, today)


def minutes(clock):
	hours, rest = clock.split(":")
	return int(hours) * 60 + int(rest)


def test_the_plan_is_the_same_for_the_same_day_and_moves_with_the_week():
	assert plan() == plan()
	monday = demo.week_start(TODAY)
	earlier = [r for r in plan()["bookings"] if r["start"].date() < monday]
	later_plan = plan(today=TODAY + timedelta(days=7))["bookings"]
	later = [r for r in later_plan if r["start"].date() < monday + timedelta(days=7)]
	assert later[0]["start"] == earlier[0]["start"] + timedelta(days=7)


def test_there_are_many_bookings_around_today_with_every_outcome_and_this_week_is_not_empty():
	rows = plan()["bookings"]
	assert 100 <= len(rows) <= 320
	assert {r["outcome"] for r in rows} == {"done", "cancelled", "noshow", "ok", "attention"}
	monday = demo.week_start(TODAY)
	for row in rows:
		day = row["start"].date()
		if day < monday:
			assert row["outcome"] in ("done", "cancelled", "noshow"), row
		elif day >= monday + timedelta(days=7):
			assert row["outcome"] in ("ok", "cancelled", "attention"), row
		else:
			assert row["outcome"] in ("ok", "done", "cancelled", "noshow"), row
		assert -30 <= (day - TODAY).days <= 31
	assert sum(r["outcome"] == "attention" for r in rows) == 1
	assert (
		sum(r["outcome"] == "noshow" for r in rows) >= 1
		and sum(r["outcome"] == "cancelled" for r in rows) >= 2
	)
	assert any(
		r["start"].date() == TODAY and r["outcome"] == "ok" for r in rows
	)  # a booking today, still to come
	assert sum(monday <= r["start"].date() < monday + timedelta(days=7) for r in rows) >= 3


def test_a_weekend_puts_this_weeks_afternoon_on_the_last_working_day():
	saturday = date(2026, 12, 5)
	monday = demo.week_start(saturday)
	rows = [
		r
		for r in plan(today=saturday)["bookings"]
		if monday <= r["start"].date() < monday + timedelta(days=7)
	]
	assert rows and all(r["start"].weekday() < 5 for r in rows)
	assert any(r["start"].weekday() == 4 and r["outcome"] == "done" for r in rows)


def test_bookers_are_realistic_repeat_customers_use_example_com_and_keep_their_phone():
	rows = plan()["bookings"]
	people = {}
	for row in rows:
		assert row["email"].endswith("@example.com") and " " not in row["email"]
		assert len(row["booker"].split()) == 2 and row["booker"].replace(" ", "").isalpha()
		assert people.setdefault(row["email"], (row["booker"], row["phone"])) == (row["booker"], row["phone"])
	assert len(people) >= 25 and "Iryna Melnyk" in {r["booker"] for r in rows}


def test_the_load_of_the_resources_in_the_default_period_is_between_a_quarter_and_two_thirds():
	"""The report "Load by Resource" opens on the last 14 days (today included); it must not look empty or full."""
	data = plan()
	low, high = TODAY - timedelta(days=13), TODAY
	days = {p["slug"]: data["schedules"][p["schedule"]]["days"] for p in data["resources"]}
	booked = {slug: 0 for slug in days}
	for row in data["bookings"]:
		if low <= row["start"].date() <= high and row["outcome"] in ("done", "noshow", "ok", "attention"):
			length, _step, _after, _price, _mode, team = demo.SERVICES[row["service"]]
			for slug in team if row["resource"] is None else (row["resource"],):
				booked[slug] += length
	for slug, minutes_booked in booked.items():
		available = sum(
			minutes(days[slug][weekday][1]) - minutes(days[slug][weekday][0])
			for weekday in ((low + timedelta(days=n)).weekday() for n in range(14))
			if weekday in days[slug]
		)
		assert 0.25 <= minutes_booked / available <= 0.66, (slug, minutes_booked, available)


def test_nobody_is_booked_twice_at_once_or_outside_the_working_hours_or_on_a_day_off():
	data = plan()
	schedules = {p["slug"]: data["schedules"][p["schedule"]]["days"] for p in data["resources"]}
	off = set(data["holidays"])
	first, last = data["time_off"]
	busy = {}
	for row in data["bookings"]:
		minutes_long, _step, after, _price, _mode, team = demo.SERVICES[row["service"]]
		people = team if row["resource"] is None else (row["resource"],)
		assert row["resource"] in (None, *team), row
		start = row["start"]
		assert start.date() not in off and start.weekday() < 5
		begin = start.hour * 60 + start.minute
		for slug in people:
			window = schedules[slug].get(start.weekday())
			assert window and minutes(window[0]) <= begin and begin + minutes_long <= minutes(window[1]), (
				slug,
				row,
			)
			if slug == "maria-bondar":
				assert not (first.date() <= start.date() <= last.date()), row
			for other in busy.get(slug, []):
				assert (
					start.date() != other[0] or begin >= other[2] or begin + minutes_long + after <= other[1]
				), (
					slug,
					row,
				)
			busy.setdefault(slug, []).append((start.date(), begin, begin + minutes_long + after))


def test_the_schedules_are_monday_to_friday_nine_to_six_with_a_short_wednesday_and_two_holidays():
	data = plan()
	week, short = data["schedules"]["week"]["days"], data["schedules"]["short"]["days"]
	assert week == {day: ("09:00", "18:00") for day in range(5)}
	assert short[2] == ("09:00", "14:00") and {d: w for d, w in short.items() if d != 2} == {
		d: w for d, w in week.items() if d != 2
	}
	assert len(data["holidays"]) == 2 and all(day.weekday() == 4 for day in data["holidays"])
	assert [WEEKDAYS[d] for d in sorted(week)] == list(WEEKDAYS[:5])


def test_the_services_and_people_are_what_the_brief_says_and_valid():
	data = plan()
	assert [slug for slug, _title in demo.RESOURCES] == [
		"olena-kovalenko",
		"andriy-shevchenko",
		"maria-bondar",
	]
	for slug, (long, step, after, price, mode, team) in demo.SERVICES.items():
		check_slug(slug)
		assert long % 5 == 0 and step % 5 == 0 and after % 5 == 0 and price > 0
		assert set(team) <= {slug for slug, _title in demo.RESOURCES}
		assert (mode == "Collective") == (slug == "workshop") and (mode != "Collective" or len(team) >= 2)
	assert (
		demo.SERVICES["consultation"][0:1] == (30,)
		and demo.SERVICES["haircut"][0] == 45
		and demo.SERVICES["workshop"][0] == 60
	)
	assert data["texts"]["place"] == "Our studio"


@pytest.mark.parametrize("language", demo.LANGUAGES)
def test_the_texts_are_plain_complete_and_free_of_test_strings(language):
	texts = plan(language)["texts"]
	assert set(texts) == set(demo.TEXTS["en"])
	blob = " ".join(str(v) for v in texts.values())
	for bad in ("ZZ", "<", ">", "&lt;", "Europe/", "Asia/", "lorem", "test"):
		assert bad.lower() not in blob.lower(), bad
	assert texts["q_discuss"].endswith("?")
	assert not {"business", "footer", "consent"} & set(texts) and "Lumina" not in blob  # no second brand
	for key in demo.SERVICES:
		title, description = texts[key]
		assert title and len(description) > 60
	assert len(texts["q_length_options"]) == 3 and len(texts["q_people_options"]) == 4


def test_the_other_two_languages_come_as_translations_and_the_language_follows_the_site():
	data = plan("uk")
	assert set(data["translations"]) == {"ru", "en"} and data["texts"]["place"] == "Наша студія"
	assert [demo.site_language(v) for v in ("uk", "ru-RU", "EN_us", "de", "", None, "uk-UA")] == [
		"uk",
		"ru",
		"en",
		"en",
		"en",
		"en",
		"uk",
	]


def test_every_question_has_an_answer_that_fits_its_type():
	data = plan("en")
	for row in data["bookings"]:
		given = dict(demo.answer_for(data, row))
		for key, kind, required in demo.QUESTIONS[row["service"]]:
			assert key in given
			if kind == "Select":
				assert given[key] in data["texts"][key + "_options"]
			if kind == "Check":
				assert given[key] in ("0", "1")
			if required and kind != "Check":
				assert given[key]


def test_the_registry_marks_and_roles_are_stable():
	assert demo.MARK == "[foss_booking:demo]" and demo.MANAGERS == {"System Manager", "Booking Manager"}


def test_every_booker_has_a_phone_number_the_booking_form_accepts():
	import re

	for row in plan()["bookings"]:
		assert re.fullmatch(r"[0-9 +_,.*#()-]{1,20}", row["phone"]), row["phone"]


def test_every_deletion_of_the_demo_is_permanent_and_by_registry_or_marker():
	"""No `Deleted Document` copy of a demo record stays behind: every `frappe.delete_doc` of the module says so."""
	import ast
	from pathlib import Path

	tree = ast.parse(Path(demo.__file__).read_text(encoding="utf-8"))
	calls = [
		node
		for node in ast.walk(tree)
		if isinstance(node, ast.Call)
		and isinstance(node.func, ast.Attribute)
		and node.func.attr == "delete_doc"
	]
	assert len(calls) >= 2
	for call in calls:
		keywords = {k.arg: getattr(k.value, "value", None) for k in call.keywords}
		assert keywords.get("delete_permanently") is True, ast.dump(call)[:80]


def test_the_force_flag_is_parsed_safely():
	assert [demo._flag(v) for v in (1, "1", "true", 0, "0", "false", "", None)] == [True] * 3 + [False] * 5
	assert demo._flag("maybe") is None


def test_an_unclear_force_is_refused_before_anything_is_made():
	answer = demo.create_demo_data("maybe")
	assert answer["status"] == "refused" and answer["reason"] == "force" and answer["message"]


def test_the_rental_plan_has_three_cranes_with_prices_specifications_and_machines():
	for language, names in (
		("en", ["Mobile crane 25 t", "Mobile crane 50 t", "Mobile crane 100 t"]),
		("uk", ["Автокран 25 т", "Автокран 50 т", "Автокран 100 т"]),
	):
		rental = demo.rental_plan(language)
		cranes = rental["cranes"]
		assert [c["title"] for c in cranes] == names
		assert [c["key"] for c in cranes] == ["crane-25", "crane-50", "crane-100"]
		assert [(c["min_hours"], c["max_hours"]) for c in cranes] == [(1, 744), (2, 744), (4, 744)]
		assert [c["rate"] for c in cranes] == [3500, 6500, 12000] and all(c["rate"] > 0 for c in cranes)
		assert [len(c["units"]) for c in cranes] == [1, 2, 1]  # two machines for the 50 t
		assert all(len(c["specs"]) == 3 and c["description"] and "<" not in c["description"] for c in cranes)
	assert demo.rental_plan("ru")["cranes"][1]["specs"][0] == ("Грузоподъёмность", "50 т")
	assert demo.rental_plan("de") == demo.rental_plan("en")  # an unknown language is English


def test_the_rental_working_hours_apply_to_the_smallest_crane_only():
	schedule = demo.rental_plan("en")["schedule"]
	assert schedule["applies_to"] == "crane-25"
	assert schedule["days"] == {d: ("08:00", "20:00") for d in range(5)}  # Monday to Friday
	assert schedule["title"] == "Demo working hours"
	# the other two cranes have no template: they work round the clock, which shows both modes
	assert [c["key"] for c in demo.rental_plan("en")["cranes"] if c["key"] != schedule["applies_to"]] == [
		"crane-50",
		"crane-100",
	]


def test_the_translations_of_a_crane_are_the_other_two_languages():
	crane = demo.rental_plan("uk")["cranes"][0]
	assert set(crane["translations"]) == {"en", "ru"}
	assert crane["translations"]["en"][0] == "Mobile crane 25 t"


def test_the_release_1_demo_plan_is_untouched_by_the_rentals():
	plan = demo.demo_plan("en", TODAY)
	assert "rentals" not in plan and set(plan["services"]) == {"consultation", "haircut", "workshop"}


def test_the_rental_demo_is_skipped_without_erpnext_and_webshop_and_says_so():
	import frappe

	assert demo.item_code("d-", "crane-25") == "D-DEMO-CRANE-25"
	frappe.apps = []
	assert demo.rentals_available() is False
	frappe.apps = ["erpnext"]
	assert demo.rentals_available() is False  # Webshop is missing too
	frappe.apps = ["erpnext", "webshop"]
	assert demo.rentals_available() is True
	source = (__import__("pathlib").Path(demo.__file__)).read_text()
	assert '"rentals_skipped": not rentals' in source and "if rplan:" in source


def _calls(module, name):
	import ast
	import inspect

	tree = ast.parse(inspect.getsource(module))
	return [
		node
		for node in ast.walk(tree)
		if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == name
	]


def test_the_demo_writes_no_look_of_the_site_only_an_empty_rental_price_list():
	"""No business name, colour, footer, contact address, consent, language, time zone or offered languages: the site and
	the kit own them. The one setting the demo may fill is an EMPTY rental price list, and the removal puts it back."""
	import inspect

	from foss_booking import demo_rentals

	for module in (demo, demo_rentals):
		for call in _calls(module, "set_single_value"):
			field = call.args[1]
			assert getattr(call.args[0], "value", None) == "Booking Settings"
			assert getattr(field, "value", None) == "rental_price_list" or getattr(field, "id", None) == "key"
		for call in _calls(module, "set_value"):
			assert getattr(call.args[0], "value", None) in ("Booking", "File", "DefaultValue"), ast_dump(
				call
			)  # File: detach only; DefaultValue: the registry
		source = inspect.getsource(module).replace(
			inspect.getsource(demo._restore), ""
		)  # it puts old values back
		for field in (
			"business_name",
			"brand_colour",
			"footer_text",
			"contact_email",
			"consent_text",
			"default_language",
			'business_time_zone"] =',
			'languages_offered",',
			"owner_decision_hours",
		):
			assert field not in source, (module.__name__, field)
	assert not hasattr(demo, "_settings")
	saves = [c for c in _calls(demo, "save") if getattr(c.func.value, "id", None) == "settings"]
	assert len(saves) == 1 and "settings.save" in inspect.getsource(demo._restore)
	restore = inspect.getsource(demo._restore)  # the `key` above: only the keys of the registry's "before"
	assert 'for key, value in reg.get("before", {}).items():' in restore
	assert not [c for c in _calls(demo_rentals, "save")]


def ast_dump(node):
	import ast

	return ast.dump(node)[:120]


class _Settings:
	def __init__(self, **values):
		self.__dict__.update(values)

	def get(self, name, default=None):
		return self.__dict__.get(name, default)

	def set(self, name, value):
		self.__dict__[name] = value

	def save(self, ignore_permissions=False):
		import frappe

		frappe.saved.append(self)


def _settings_doc(frappe):
	doc = _Settings(
		translations=[{"language": "uk", "field": "consent_text", "text": "own"}],
		languages_offered=[{"language": "uk"}],
		rental_price_list="Demo rental",
	)
	frappe.docs[("Booking Settings", "Booking Settings")] = doc
	return doc


def test_the_removal_puts_back_only_what_this_demo_changed(frappe, monkeypatch):
	doc = _settings_doc(frappe)
	monkeypatch.setattr(frappe, "clear_cache", lambda **kwargs: None, raising=False)
	demo._restore({"names": {}, "before": {"rental_price_list": ""}})
	assert frappe.values[("Booking Settings", "Booking Settings", "rental_price_list")] == ""
	assert doc.translations == [{"language": "uk", "field": "consent_text", "text": "own"}]
	assert doc.languages_offered == [{"language": "uk"}]
	assert frappe.saved == []  # not the whole form: one that does not validate yet must not stop the removal


def test_the_removal_of_a_demo_made_by_an_earlier_version_still_puts_its_settings_back(frappe):
	doc = _settings_doc(frappe)
	demo._restore(
		{
			"before": {"business_name": "Own", "brand_colour": None},
			"before_translations": [],
			"before_offered": [],
		}
	)
	assert doc.business_name == "Own" and doc.brand_colour is None
	assert doc.translations == [] and doc.languages_offered == []


def test_the_time_unit_of_the_cranes_is_erpnexts_hour_in_every_language():
	# a unit name is master data in one language: the shop translates "Hour" where it shows it (`shop.product_page`)
	assert [demo.rental_plan(code)["texts"]["uom"] for code in ("uk", "ru", "en", "de")] == ["Hour"] * 4


def _unit(frappe, monkeypatch, existing, name):
	from foss_booking import demo_rentals

	made = []
	monkeypatch.setattr(
		frappe.db, "exists", lambda doctype, key=None: (doctype, key) in existing, raising=False
	)
	monkeypatch.setattr(demo, "_insert", lambda reg, doctype, **values: made.append((doctype, values)))
	return demo_rentals.hour_unit({"names": {}}, name), made


def test_the_hour_of_the_site_is_used_as_it_is_and_never_made_or_registered(frappe, monkeypatch):
	unit, made = _unit(frappe, monkeypatch, {("UOM", "Hour")}, "Hour")
	assert unit == "Hour" and made == []
	unit, made = _unit(frappe, monkeypatch, set(), "Hour")
	assert unit == "Nos" and made == []  # an English site without ERPNext's units


def test_the_removal_detaches_real_files_before_it_deletes_the_items_and_the_unit_last():
	import inspect

	source = inspect.getsource(demo._remove)
	assert source.index("_detach_real_files(reg)") < source.index('"Website Item",') < source.index('"File",')
	assert source.index('"File",') < source.index("_remove_unit(reg)")


class _UnitDb:
	"""Just enough of `frappe.db` for the unit removal: rows by doctype, a savepoint that can be rolled back."""

	def __init__(self, rows):
		self.rows, self.saved, self.log = rows, None, []

	def exists(self, doctype, name=None):
		return name in self.rows.get(doctype, set())

	def savepoint(self, name):
		self.saved = (name, {k: set(v) for k, v in self.rows.items()})

	def rollback(self, save_point=None):
		assert save_point == self.saved[0]
		self.rows = self.saved[1]
		self.log.append("rollback")


def _unit_removal(frappe, monkeypatch, used):
	db = _UnitDb({"UOM": {"Година"}, "UOM Conversion Factor": {"MAT-UOM-CNV-1"}})
	monkeypatch.setattr(frappe, "db", db)
	monkeypatch.setattr(frappe, "LinkExistsError", type("LinkExistsError", (Exception,), {}), raising=False)
	monkeypatch.setattr(frappe, "local", type("Local", (), {"message_log": []})())

	def delete_doc(doctype, name, **kwargs):
		if doctype == "UOM" and used:
			frappe.local.message_log.append("linked")
			raise frappe.LinkExistsError(name)
		assert doctype == "UOM Conversion Factor" or kwargs.get("force") is not True  # the unit: never forced
		db.rows[doctype].discard(name)

	monkeypatch.setattr(frappe, "delete_doc", delete_doc, raising=False)
	demo._remove_unit({"names": {"UOM": ["Година"], "UOM Conversion Factor": ["MAT-UOM-CNV-1"]}})
	return db


def test_an_unused_unit_the_demo_made_goes_with_its_conversion(frappe, monkeypatch):
	db = _unit_removal(frappe, monkeypatch, used=False)
	assert db.rows == {"UOM": set(), "UOM Conversion Factor": set()} and db.log == []


def test_a_unit_a_real_record_uses_stays_with_its_conversion_and_without_a_message(frappe, monkeypatch):
	db = _unit_removal(frappe, monkeypatch, used=True)
	assert db.rows == {"UOM": {"Година"}, "UOM Conversion Factor": {"MAT-UOM-CNV-1"}} and db.log == [
		"rollback"
	]
	assert frappe.local.message_log == []


def test_a_real_file_attached_to_a_demo_item_is_detached_before_the_item_goes(frappe, monkeypatch):
	calls = []

	class Db:
		def set_value(self, doctype, filters, values, update_modified=True):
			calls.append((doctype, filters, values, update_modified))

	monkeypatch.setattr(frappe, "db", Db())
	reg = {
		"started": "2026-12-05 10:00:00",
		"names": {"Item": ["DEMO-CRANE-50"], "Website Item": ["WEB-ITM-1"]},
	}
	demo._detach_real_files(reg)
	empty = {"attached_to_doctype": None, "attached_to_name": None, "attached_to_field": None}
	assert calls == [
		(
			"File",
			{
				"attached_to_doctype": d,
				"attached_to_name": ["in", [n]],
				"creation": ["<", "2026-12-05 10:00:00"],
			},
			empty,
			False,
		)
		for d, n in (("Item", "DEMO-CRANE-50"), ("Website Item", "WEB-ITM-1"))
	]
	calls.clear()
	demo._detach_real_files({"names": {"Item": ["X"]}})  # no start time (nothing made): nothing touched
	assert calls == []


def test_every_crane_has_its_own_flat_picture_and_a_bigger_crane_has_a_longer_boom():
	import math
	import xml.etree.ElementTree as ET
	from pathlib import Path

	images = Path(demo.__file__).parent / "public" / "images" / "demo"
	booms = []
	for key, *_rest in demo.RENTALS:
		root = ET.parse(images / f"{key}.svg").getroot()
		tags = {element.tag.split("}")[-1] for element in root.iter()}
		assert not tags & {
			"text",
			"image",
			"script",
			"style",
			"a",
			"foreignObject",
		}  # no text, photo, script, link
		line = next(e for e in root.iter() if e.tag.endswith("line"))  # the first line is the boom
		booms.append(
			math.dist(
				(float(line.get("x1")), float(line.get("y1"))), (float(line.get("x2")), float(line.get("y2")))
			)
		)
	assert booms == sorted(booms) and len(set(booms)) == 3
	for key, *_rest in demo.RENTALS:  # the picture the demo uses is the PNG drawn from the SVG, 800 x 480
		head = (images / f"{key}.png").read_bytes()[:24]
		assert head[:8] == b"\x89PNG\r\n\x1a\n" and head[16:24] == (800).to_bytes(4, "big") + (480).to_bytes(
			4, "big"
		)


def test_each_crane_item_gets_its_picture_as_a_registered_public_file(frappe, monkeypatch, tmp_path):
	from foss_booking import demo_rentals

	(tmp_path / "crane-25.png").write_bytes(b"PNG")
	monkeypatch.setattr(frappe, "get_app_path", lambda app, *parts: str(tmp_path / parts[-1]), raising=False)
	made = []

	def insert(reg, doctype, **values):
		made.append((doctype, values))
		return type("File", (), {"file_url": "/files/" + values["file_name"]})()

	monkeypatch.setattr(demo, "_insert", insert)
	assert demo_rentals.picture({"names": {}}, "crane-25") == "/files/crane-25.png"
	assert made == [("File", {"file_name": "crane-25.png", "content": b"PNG", "is_private": 0})]
	assert 'image=picture(reg, crane["key"])' in __import__("inspect").getsource(demo_rentals.make)


def test_a_site_without_webshop_gets_a_plain_message_that_the_rentals_were_not_made():
	import inspect

	source = inspect.getsource(demo._create)
	assert 'answer["message"] = _(MSG_NO_RENTALS)' in source and "if not rentals:" in source
	assert "Webshop" in demo.MSG_NO_RENTALS and "ERPNext" not in demo.MSG_NO_RENTALS


def test_a_site_without_a_business_time_zone_is_refused_before_anything_is_made(frappe, monkeypatch):
	"""The demo never sets the time zone (the owner's choice): without it the answer says what to do, nothing is made."""
	frappe.roles.append("Booking Manager")
	monkeypatch.setattr(demo, "registry", lambda: None)
	monkeypatch.setattr(demo, "_save", lambda reg: pytest.fail("nothing may be written"))
	answer = demo.create_demo(force=True)
	assert answer == {"status": "refused", "reason": "zone", "message": demo.MSG_NO_ZONE}
	frappe.values[("Booking Settings", "Booking Settings", "business_time_zone")] = "Europe/Kyiv"
	monkeypatch.setattr(demo, "real_bookings", lambda: 1)
	assert demo.create_demo()["reason"] == "bookings"  # with a zone the next guard answers


def test_the_demo_bookers_live_in_the_business_zone_not_a_fixed_one():
	import inspect

	source = inspect.getsource(demo._bookings)
	assert '"time_zone": zone,' in source and "Europe/" not in inspect.getsource(demo)


# --- the demo in the language of the user who makes it ----------------------------------------------------------------

WRONG = {  # the letters a text of the language never has
	"en": re.compile("[А-Яа-яЁёІіЇїЄєҐґ]"),
	"uk": re.compile("[A-Za-zЫыЭэЪъЁё]"),  # no Latin and none of the letters only Russian has
	"ru": re.compile("[A-Za-zІіЇїЄєҐґ]"),  # no Latin and none of the letters only Ukrainian has
}


def strings_of(value):
	"""Every string inside a plan part (dicts, lists, tuples)."""
	if isinstance(value, str):
		yield value
	elif isinstance(value, dict):
		for item in value.values():
			yield from strings_of(item)
	elif isinstance(value, (list, tuple)):
		for item in value:
			yield from strings_of(item)


def texts_of(language):
	"""`[(language, text)]`: every text the demo shows for the language `language`, as the plan holds it: the texts, the
	titles, the names of the specialists, machines and bookers, the rental texts, and the translations (each held to its
	own language)."""
	data, rental = plan(language), demo.rental_plan(language)
	# the time unit is ERPNext's "Hour" in every language: master data, translated where the shop shows it
	rental_texts = {key: text for key, text in rental["texts"].items() if key != "uom"}
	found = [(language, text) for text in strings_of([data["texts"], rental_texts])]
	found += [(language, s["title"]) for s in data["schedules"].values()]
	found += [(language, row["booker"]) for row in data["bookings"]]
	for code, texts in data["translations"].items():
		found += [(code, text) for text in strings_of(texts)]
	for person in data["resources"]:
		found += [(language, person["title"])] + list(person["translations"].items())
	for crane in rental["cranes"]:
		found += [
			(language, text) for text in strings_of([crane["title"], crane["description"], crane["specs"]])
		]
		for code, pair in crane["translations"].items():
			found += [(code, text) for text in pair]
		for machine in crane["units"]:
			found += [(language, machine["title"])] + list(machine["translations"].items())
	return found


@pytest.mark.parametrize("language", demo.LANGUAGES)
def test_no_text_of_a_plan_is_in_the_wrong_script(language):
	"""A Ukrainian or Russian plan has no English word and no letter of the other language; an English plan no Cyrillic."""
	found = texts_of(language)
	assert len(found) > 200 and {code for code, _text in found} == set(demo.LANGUAGES)
	for code, text in found:
		assert not WRONG[code].search(text), (language, code, text)


def test_the_script_check_catches_a_foreign_word():
	assert (
		WRONG["uk"].search("Стрижка Haircut") and WRONG["uk"].search("Мыло") and WRONG["ru"].search("Їдальня")
	)
	assert WRONG["en"].search("Crane Кран") and WRONG["ru"].search("Haircut")
	assert not WRONG["ru"].search("Грузоподъёмность") and not WRONG["en"].search("Mobile crane 25 t")
	assert not WRONG["uk"].search("Консультація, п'яти людей")


def test_the_specialists_are_named_in_each_language_and_the_other_two_are_translations():
	names = {code: [p["title"] for p in plan(code)["resources"]] for code in demo.LANGUAGES}
	assert names["uk"] == ["Олена Коваленко", "Андрій Шевченко", "Марія Бондар"]
	assert names["ru"] == ["Елена Коваленко", "Андрей Шевченко", "Мария Бондарь"]
	assert names["en"] == ["Olena Kovalenko", "Andriy Shevchenko", "Maria Bondar"]
	for code in demo.LANGUAGES:
		for person in plan(code)["resources"]:
			expected = {c: n for c, n in dict(demo.RESOURCES)[person["slug"]].items() if c != code}
			assert set(person["translations"]) == set(demo.LANGUAGES) - {code}
			assert person["translations"] == expected


def test_the_bookers_are_named_in_the_language_but_their_addresses_do_not_change():
	rows = {code: plan(code)["bookings"] for code in demo.LANGUAGES}
	assert len({len(r) for r in rows.values()}) == 1
	assert (
		[r["email"] for r in rows["uk"]]
		== [r["email"] for r in rows["en"]]
		== [r["email"] for r in rows["ru"]]
	)
	assert {r["booker"] for r in rows["uk"]} >= {"Ірина Мельник", "Олександр Ткаченко"}
	assert {r["booker"] for r in rows["ru"]} >= {"Ирина Мельник", "Александр Ткаченко"}
	assert all(r["email"].isascii() and r["phone"].isascii() for r in rows["uk"])
	assert all(len(names) == 3 for names in demo.BOOKERS)
	assert len({names[0] for names in demo.BOOKERS}) == len(demo.BOOKERS)


def test_the_machines_are_named_in_each_language_with_the_other_two_as_translations():
	machines = demo.rental_plan("uk")["cranes"][1]["units"]
	assert [m["title"] for m in machines] == ["Автокран 50 т, машина 1", "Автокран 50 т, машина 2"]
	assert machines[0]["translations"] == {
		"ru": "Автокран 50 т, машина 1",
		"en": "Mobile crane 50 t, machine 1",
	}
	assert demo.rental_plan("en")["cranes"][1]["units"][1]["title"] == "Mobile crane 50 t, machine 2"
	assert demo.rental_plan("ru")["cranes"][0]["units"][0]["translations"]["uk"] == "Автокран 25 т, машина 1"


def test_every_service_and_crane_carries_the_other_two_languages():
	for language in demo.LANGUAGES:
		data = plan(language)
		for key in demo.SERVICES:
			assert set(data["translations"]) == set(demo.LANGUAGES) - {language}
			assert all(t[key][0] and t[key][1] for t in data["translations"].values())
		for crane in demo.rental_plan(language)["cranes"]:
			assert set(crane["translations"]) == set(demo.LANGUAGES) - {language}
			assert all(all(texts) for texts in crane["translations"].values())


def test_the_place_of_a_service_and_of_a_rental_is_translated_into_the_other_two_languages():
	"""The mails print the Offer's own place text: each language needs a `location_text` row in its own words."""
	from foss_booking import demo_rentals

	for language in demo.LANGUAGES:
		data, others = plan(language), set(demo.LANGUAGES) - {language}
		rows = demo._translations(data, lambda t: demo._offer_fields(t, "consultation"))
		assert {r["language"]: r["text"] for r in rows if r["field"] == "location_text"} == {
			code: demo.TEXTS[code]["place"] for code in others
		}
		for crane in demo.rental_plan(language)["cranes"]:
			rows = demo_rentals.offer_translations(crane)
			assert {r["language"]: r["text"] for r in rows if r["field"] == "location_text"} == {
				code: demo.RENTAL_TEXTS[code]["site"] for code in others
			}
	assert len({demo.TEXTS[code]["place"] for code in demo.LANGUAGES}) == 3


def _translate(monkeypatch, language):
	import sys
	import types

	monkeypatch.setitem(
		sys.modules, "frappe.translate", types.SimpleNamespace(get_user_lang=lambda: language)
	)


def test_the_language_of_the_demo_is_the_one_of_the_user_who_makes_it(monkeypatch):
	for given, expected in (
		("uk", "uk"),
		("ru", "ru"),
		("en", "en"),
		("uk-UA", "uk"),
		("de", "en"),
		(None, "en"),
	):
		_translate(monkeypatch, given)
		assert demo.creator_language() == expected


def test_a_demo_made_without_a_language_follows_the_user_and_a_given_language_wins(frappe, monkeypatch):
	"""The language is not read from System Settings: the plan is made in the language of the user who runs it."""
	frappe.roles.append("Booking Manager")
	frappe.values[("Booking Settings", "Booking Settings", "business_time_zone")] = "Europe/Kyiv"
	frappe.values[("System Settings", "System Settings", "language")] = "en"
	monkeypatch.setattr(demo, "registry", lambda: None)
	monkeypatch.setattr(demo, "real_bookings", lambda: 0)

	class Stop(Exception):
		pass

	seen = []

	def stop(language, today):
		seen.append(language)
		raise Stop

	monkeypatch.setattr(demo, "demo_plan", stop)
	_translate(monkeypatch, "ru")
	for given in (None, "uk", "de"):
		with pytest.raises(Stop):
			demo.create_demo(language=given, today=TODAY)
	assert seen == ["ru", "uk", "en"]


def test_the_status_names_the_language_a_demo_made_now_would_have(frappe, monkeypatch):
	frappe.roles.append("Booking Manager")
	monkeypatch.setattr(demo, "registry", lambda: None)
	monkeypatch.setattr(demo, "real_bookings", lambda: 2)
	monkeypatch.setattr(demo, "_queued", lambda: False)
	for code, name in (("uk", "Українська"), ("ru", "Русский"), ("en", "English")):
		_translate(monkeypatch, code)
		assert demo.status() == {
			"demo": False,
			"running": False,
			"bookings": 2,
			"language": code,
			"language_name": name,
		}


def test_the_removal_does_not_depend_on_a_language_or_a_plan():
	"""A demo made by an older version, in any language, is removed by its registry and the marker alone."""
	import inspect

	for function in (demo.remove_demo, demo._remove, demo._in_use):
		source = inspect.getsource(function)
		assert "language" not in source and "demo_plan" not in source and "rental_plan" not in source


def test_the_confirmation_of_the_desk_action_names_the_language_of_the_user():
	from pathlib import Path

	folder = Path(demo.__file__).parent / "online_booking/doctype/booking_settings"
	script = (folder / "booking_settings.js").read_text(encoding="utf-8")
	assert '"foss_booking.demo.demo_status"' in script and "language_name" in script
	assert "The demo will be created in this language, the language of your user: {0}." in script
	assert "frappe.confirm(ask + where," in script


# --- one run at a time, a half-made demo, the background job of the Desk action ---------------------------------------


def _ready_to_make(frappe, monkeypatch, registry=None):
	"""A site where the demo may be made; `made` records the language each making started with (it stops there)."""
	frappe.roles.append("Booking Manager")
	frappe.values[("Booking Settings", "Booking Settings", "business_time_zone")] = "Europe/Kyiv"
	monkeypatch.setattr(demo, "registry", lambda: registry)
	monkeypatch.setattr(demo, "real_bookings", lambda: 0)
	monkeypatch.setattr(demo, "_conflicts", lambda plan, prefix: None)
	monkeypatch.setattr(demo, "rentals_available", lambda: False)
	monkeypatch.setattr(demo, "_in_use", lambda reg: 0)
	clock = types.SimpleNamespace(getdate=lambda: TODAY, now_datetime=lambda: "2026-12-04 10:00:00")
	monkeypatch.setattr(frappe, "utils", clock, raising=False)
	monkeypatch.setattr(frappe, "flags", types.SimpleNamespace(), raising=False)
	removed, made = [], []

	def make_all(reg, plan, prefix, now, rplan=None, progress=None):
		made.append(plan["language"])

	monkeypatch.setattr(demo, "_remove", lambda reg: removed.append(reg) or 0)
	monkeypatch.setattr(demo, "_make_all", make_all)
	saved = []
	monkeypatch.setattr(demo, "_save", lambda reg: saved.append(dict(reg)))
	return removed, made, saved


def test_a_finished_demo_exists_and_one_being_made_elsewhere_is_running(frappe, monkeypatch):
	removed, made, saved = _ready_to_make(frappe, monkeypatch, {"names": {}, "before": {}})
	assert demo.create_demo(language="en", today=TODAY) == {
		"status": "exists"
	}  # a registry of an earlier version too
	frappe.locked = True
	assert demo.create_demo(language="en", today=TODAY) == {"status": "running", "message": demo.MSG_RUNNING}
	assert removed == made == saved == []


def test_a_half_made_demo_is_removed_and_made_again_and_marked_finished_only_at_the_end(frappe, monkeypatch):
	half = {"names": {"Booking": ["BKG-1"]}, "before": {}, "building": True}
	removed, made, saved = _ready_to_make(frappe, monkeypatch, half)
	answer = demo.create_demo(language="uk", today=TODAY)
	assert answer["status"] == "created" and removed == [half] and made == ["uk"]
	assert saved[0]["building"] is True and "building" not in saved[-1]
	assert frappe.flags.foss_booking_no_mail is False


def test_a_half_made_demo_that_real_bookings_or_orders_use_is_refused_not_removed(frappe, monkeypatch):
	half = {"names": {"Booking Offer": ["consultation"]}, "before": {}, "building": True}
	removed, made, saved = _ready_to_make(frappe, monkeypatch, half)
	monkeypatch.setattr(demo, "_in_use", lambda reg: 2 if reg is half else 0)
	answer = demo.create_demo(language="en", today=TODAY)
	assert answer == {"status": "refused", "reason": "in_use", "bookings": 2, "message": demo.MSG_IN_USE}
	assert removed == made == saved == []


def test_the_desk_shows_a_running_or_failed_answer_as_a_message_and_closes_the_progress_bar():
	from pathlib import Path

	folder = Path(demo.__file__).parent / "online_booking/doctype/booking_settings"
	script = (folder / "booking_settings.js").read_text(encoding="utf-8")
	body = script[script.index("function demo_answer") : script.index("function remove_demo")]
	assert "frappe.hide_progress();" in body
	assert '["refused", "failed", "running"].includes(result.status)' in body


def test_the_status_tells_a_half_made_demo_from_a_finished_one_and_says_when_it_runs(frappe, monkeypatch):
	frappe.roles.append("Booking Manager")
	monkeypatch.setattr(demo, "real_bookings", lambda: 0)
	monkeypatch.setattr(demo, "_queued", lambda: False)
	_translate(monkeypatch, "en")
	monkeypatch.setattr(demo, "registry", lambda: {"names": {}, "building": True})
	assert demo.status()["demo"] is False and demo.status()["running"] is False
	frappe.locked = True
	assert demo.status()["running"] is True
	monkeypatch.setattr(demo, "registry", lambda: {"names": {}})
	assert demo.status()["demo"] is True


def test_the_desk_action_checks_at_once_and_leaves_the_making_to_one_background_job(frappe, monkeypatch):
	_removed, made, saved = _ready_to_make(frappe, monkeypatch)
	_translate(monkeypatch, "ru")
	queued = []
	monkeypatch.setattr(
		frappe, "enqueue", lambda method, **kwargs: queued.append((method, kwargs)), raising=False
	)
	monkeypatch.setattr(demo, "_queued", lambda: False)
	assert demo.create_demo_data() == {"status": "queued"}
	assert queued == [
		(
			"foss_booking.demo.create_in_background",
			{
				"queue": "long",
				"job_id": demo.JOB,
				"deduplicate": True,
				"enqueue_after_commit": True,
				"force": False,
				"language": "ru",
			},
		)
	]
	assert made == saved == []  # nothing is made in the request
	monkeypatch.setattr(demo, "real_bookings", lambda: 3)
	assert demo.create_demo_data()["reason"] == "bookings" and len(queued) == 1  # refused at once
	monkeypatch.setattr(demo, "_queued", lambda: True)
	assert demo.create_demo_data(1)["status"] == "running" and len(queued) == 1


def test_the_job_shows_its_progress_and_sends_the_answer_or_the_failure_to_the_user(frappe, monkeypatch):
	import sys

	monkeypatch.setitem(
		sys.modules, "frappe.translate", types.SimpleNamespace(get_user_lang=lambda user=None: "uk")
	)
	sent, shown = [], []
	publish = lambda event, message, user=None: sent.append((event, message, user))
	monkeypatch.setattr(frappe, "publish_realtime", publish, raising=False)
	monkeypatch.setattr(
		frappe, "publish_progress", lambda percent, title=None: shown.append(percent), raising=False
	)

	def create(force, language, progress):
		progress(0, 4)
		progress(4, 4)
		return {"status": "created", "bookings": 4}

	monkeypatch.setattr(demo, "create_demo", create)
	demo.create_in_background(False, "uk")
	assert shown == [0, 100] and sent == [(demo.EVENT, {"status": "created", "bookings": 4}, "Administrator")]
	assert frappe.local.lang == "uk"

	def fail(**kwargs):
		raise RuntimeError("boom")

	monkeypatch.setattr(demo, "create_demo", fail)
	with pytest.raises(RuntimeError):
		demo.create_in_background(False, "uk")
	assert sent[-1] == (demo.EVENT, {"status": "failed", "message": demo.MSG_FAILED}, "Administrator")


def test_the_removal_waits_for_a_demo_being_made(frappe, monkeypatch):
	frappe.roles.append("Booking Manager")
	monkeypatch.setattr(demo, "registry", lambda: pytest.fail("nothing may be read"))
	monkeypatch.setattr(demo, "_queued", lambda: True)
	assert demo.remove_demo()["reason"] == "running"
	monkeypatch.setattr(demo, "_queued", lambda: False)
	frappe.locked = True
	assert demo.remove_demo() == {"status": "refused", "reason": "running", "message": demo.MSG_RUNNING}


def test_the_registry_clears_the_site_cache_once_not_for_every_record(frappe, monkeypatch):
	"""`set_global` clears the whole cache of the site: only the first write of the registry uses it."""
	rows, calls = {}, []

	def set_global(key, value):
		calls.append("set_global")
		rows[key] = value

	def set_value(doctype, where, field, value, update_modified=True):
		calls.append("set_value")
		assert (doctype, where["defkey"], where["parent"], field) == (
			"DefaultValue",
			demo.REGISTRY,
			"__global",
			"defvalue",
		)
		rows[where["defkey"]] = value

	monkeypatch.setattr(frappe.db, "exists", lambda doctype, where: where["defkey"] in rows, raising=False)
	monkeypatch.setattr(frappe.db, "set_global", set_global, raising=False)
	monkeypatch.setattr(frappe.db, "set_value", set_value, raising=False)
	monkeypatch.setattr(frappe.db, "commit", lambda: None, raising=False)
	reg = {"names": {}, "before": {}}
	for name in ("BKG-1", "BKG-2", "BKG-3"):
		demo._remember(reg, "Booking", name)
	assert calls == ["set_global", "set_value", "set_value"]
	assert '"BKG-3"' in rows[demo.REGISTRY]
