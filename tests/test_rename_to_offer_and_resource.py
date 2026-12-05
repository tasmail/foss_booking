"""PR1: the earlier names are gone from the code, the rename patch matches the DocType files, one Item has one Offer,
the old placeholder of the mail texts still works and the reply address has its chain."""

import json
import re
from pathlib import Path

import pytest
from strings import PACKAGE, doctype_files

from foss_booking import rules
from foss_booking.notify import content
from foss_booking.patches import rename_to_offer_and_resource as patch

OLD = re.compile(r"specialist|event.?type", re.IGNORECASE)
PATCH = "patches/rename_to_offer_and_resource.py"
# the only places that may still say the earlier name: the patch itself, the placeholder alias and the ERPNext Event field
ALLOWED = {
	"rules.py": ('PLACEHOLDER_ALIASES = {"specialist": "resource"}',),
	"booking_core/erp.py": ('"event_type": "Public",',),
}


def files():
	for path in sorted(PACKAGE.rglob("*")):
		if path.is_file() and path.suffix in {".py", ".json", ".js", ".html", ".css", ".csv", ".txt", ".md"}:
			yield path


def test_no_earlier_name_is_left_in_a_file_or_a_path_of_the_app():
	found = []
	for path in files():
		relative = path.relative_to(PACKAGE).as_posix()
		if relative == PATCH:
			continue
		if OLD.search(relative):
			found.append(relative)
		allowed = ALLOWED.get(relative, ())
		for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
			if OLD.search(line) and not any(text in line for text in allowed):
				found.append(f"{relative}:{number}")
	assert not found, found


def metas():
	return {
		meta["name"]: meta for meta in (json.loads(p.read_text(encoding="utf-8")) for p in doctype_files())
	}


def test_the_patch_is_the_first_pre_model_sync_patch():
	text = (PACKAGE / "patches.txt").read_text(encoding="utf-8")
	pre = text.split("[post_model_sync]")[0]
	assert "foss_booking.patches.rename_to_offer_and_resource" in pre
	assert (PACKAGE / PATCH).exists()


def test_the_patch_covers_every_old_name_it_must_rename():
	assert [new for _old, new in patch.DOCTYPES] == [
		"Booking Offer Resource",
		"Booking Offer Question",
		"Booking Offer",
		"Booking Resource Row",
		"Booking Resource Connection",
		"Booking Resource",
	]
	assert {(t, o, n) for t, o, n in patch.COLUMNS} == {
		("Booking", "event_type", "offer"),
		("Booking", "specialist", "resource"),
		("Booking Calendar Connection", "specialist", "resource"),
		("Booking Offer Resource", "specialist", "resource"),
		("Booking Resource Row", "specialist", "resource"),
		("Booking Slot Cell", "specialist", "resource"),
		("Booking Schedule Scope", "product", "offer"),
	}
	assert {(t, o, n) for t, o, n in patch.PARENTFIELDS} == {
		("Booking Offer Resource", "specialists", "resources"),
		("Booking Resource Row", "specialist_rows", "resource_rows"),
	}
	assert [(d, o, n) for d, o, n in patch.RECORDS] == [
		("Role", "Booking Specialist", "Booking Resource"),
		("Report", "Load by Specialist", "Load by Resource"),
		("Dashboard Chart Source", "Bookings by Specialist", "Bookings by Resource"),
		("Dashboard Chart", "Bookings by Specialist", "Bookings by Resource"),
	]
	assert {name for _t, name in patch.OLD_INDEXES} == {
		"event_type_start_utc_index",
		"specialist_start_utc_index",
		"specialist_parent_index",
	}


def test_every_renamed_doctype_and_column_exists_in_the_new_files():
	found = metas()
	for old, new in patch.DOCTYPES:
		assert new in found and old not in found, (old, new)
	for doctype, old, new in patch.COLUMNS + patch.PARENTFIELDS:
		fields = {f["fieldname"] for f in found[doctype]["fields"]} if doctype in found else set()
		if (doctype, old, new) in patch.PARENTFIELDS:
			parents = {
				f["fieldname"]
				for meta in found.values()
				for f in meta["fields"]
				if f.get("options") == doctype
			}
			assert new in parents and old not in parents, (doctype, old, new)
		else:
			assert new in fields and old not in fields, (doctype, old, new)
	assert {"Offer", "Item Group"} == set(
		{f["fieldname"]: f for f in found["Booking Schedule Scope"]["fields"]}["scope_type"]["options"].split(
			"\n"
		)
	)
	cells = {f["fieldname"] for f in found["Booking Slot Cell"]["fields"]}
	assert "resource" in cells and "specialist" not in cells


def test_the_records_of_the_patch_are_the_names_the_new_files_carry():
	renamed = {new for _doctype, _old, new in patch.RECORDS}
	for report in (PACKAGE / "online_booking/report").glob("*/*.json"):
		meta = json.loads(report.read_text(encoding="utf-8"))
		if meta["name"] in renamed:
			assert report.parent.name == "load_by_resource"
	chart = json.loads(
		(PACKAGE / "online_booking/dashboard_chart/bookings_by_resource/bookings_by_resource.json").read_text(
			encoding="utf-8"
		)
	)
	assert chart["name"] == "Bookings by Resource" and chart["source"] == "Bookings by Resource"
	assert ("Role", "Booking Specialist", "Booking Resource") in patch.RECORDS


def test_the_default_mail_labels_are_rewritten_and_an_owner_text_is_left_alone():
	for pattern, label in patch.LABELS:
		assert "{{ resource }}" in label
	body = "Customer: {{ booker_name }}.\nSpecialist: {{ specialist }}."
	new = body
	for pattern, label in patch.LABELS:
		new = pattern.sub(label, new)
	assert new == "Customer: {{ booker_name }}.\nResource: {{ resource }}."
	own = "Hello, your specialist is {{ specialist }}"
	assert all(pattern.sub(label, own) == own for pattern, label in patch.LABELS)


def test_the_old_placeholder_is_still_accepted_and_filled_with_the_new_value():
	assert "specialist" not in rules.PLACEHOLDERS and "resource" in rules.PLACEHOLDERS
	rules.check_template("Hello {{ specialist }} and {{ resource }}")
	assert rules.render_text("{{ specialist }}|{{ resource }}", {"resource": "Olena"}) == "Olena|Olena"
	assert rules.render_text("{{ specialist }}", {"resource": "<b>"}, html=True) == "&lt;b&gt;"
	with pytest.raises(rules.RuleError):
		rules.check_template("{{ specialists }}")


def test_the_reply_address_is_the_offers_then_the_settings_then_nothing():
	assert content.reply_address("offer@example.com", "settings@example.com") == "offer@example.com"
	assert content.reply_address("", "settings@example.com") == "settings@example.com"
	assert content.reply_address(None, None) == ""
	assert content.reply_address(" offer@example.com\n", "") == "offer@example.com"


def test_the_offer_has_the_reply_address_field_and_a_unique_item_link():
	offer = {f["fieldname"]: f for f in metas()["Booking Offer"]["fields"]}
	assert offer["contact_email"]["options"] == "Email"
	assert offer["item"]["fieldtype"] == "Link" and offer["item"]["unique"] == 1
	source = Path(PACKAGE / "online_booking/doctype/booking_offer/booking_offer.py").read_text(
		encoding="utf-8"
	)
	assert "self.check_item_unique()" in source
