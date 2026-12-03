import csv
import importlib
import json
from pathlib import Path

try:
	import tomllib
except ModuleNotFoundError:  # Python 3.10
	import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "foss_booking"
SETTINGS = PACKAGE / "online_booking" / "doctype" / "booking_settings" / "booking_settings.json"


def test_hooks_name_the_app_and_hooks_that_exist():
	hooks = importlib.import_module("foss_booking.hooks")
	assert hooks.app_name == "foss_booking"
	assert hooks.required_apps == ["frappe"]
	for path in [*hooks.after_install, *hooks.after_migrate]:
		module, function = path.rsplit(".", 1)
		assert callable(getattr(importlib.import_module(module), function))


def test_the_module_in_modules_txt_has_its_folder_and_the_settings_doctype():
	assert "Online Booking" in (PACKAGE / "modules.txt").read_text().splitlines()
	doctype = json.loads(SETTINGS.read_text())
	assert doctype["issingle"] == 1 and doctype["module"] == "Online Booking"
	fields = {field["fieldname"]: field for field in doctype["fields"]}
	assert fields["enabled"]["default"] == "0"  # the public part is closed until the owner opens it
	module = importlib.import_module("foss_booking.online_booking.doctype.booking_settings.booking_settings")
	assert module.BookingSettings


def test_the_roles_are_made_once(frappe):
	from foss_booking import install

	install.after_install()
	install.ensure_roles()

	assert [row["role_name"] for row in frappe.inserted] == ["Booking Manager", "Booking Specialist"]


def test_the_translations_cover_every_label_of_the_skeleton():
	doctype = json.loads(SETTINGS.read_text())
	labels = {"Online Booking", "Booking Manager", "Booking Specialist"}
	for field in doctype["fields"]:
		labels |= {field["label"], field.get("description", "")} - {""}
	for language in ("uk", "ru"):
		with open(PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline="") as handle:
			translated = {row[0]: row[1] for row in csv.reader(handle)}
		missing = labels - translated.keys()
		assert not missing, f"{language}.csv lacks {sorted(missing)}"
		assert all(translated[label].strip() for label in labels)


def test_frappe_is_a_bench_dependency_not_a_pip_one():
	project = tomllib.loads((ROOT / "pyproject.toml").read_text())
	assert project["project"]["dependencies"] == []
	assert project["tool"]["bench"]["frappe-dependencies"]["frappe"] == ">=15.0.0,<16.0.0"
