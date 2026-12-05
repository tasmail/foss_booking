"""The hooks that tie the app to website_kit: the colour default and the menu entry (a fake kit, no site)."""

import types

import pytest
from strings import PACKAGE

from foss_booking import install, integration
from foss_booking.design import tokens
from foss_booking.online_booking.doctype.booking_settings.booking_settings import BookingSettings


@pytest.fixture
def kit(frappe):
	"""A fake kit: `frappe.get_hooks` lists providers, `frappe.get_attr` returns their functions."""
	providers = {}
	frappe.get_hooks = lambda name: list(providers) if name == integration.HOOK else []
	frappe.get_attr = lambda path: providers[path]
	yield providers
	del frappe.get_hooks, frappe.get_attr


def test_without_a_kit_the_colour_is_what_it_was(frappe):
	assert integration.effective_colour("") is None and integration.effective_colour(None) is None
	assert integration.effective_colour("#112233") == "#112233"
	plain = tokens.apply_brand(tokens.default_tokens(), "", None, "X")
	assert tokens.apply_brand(tokens.default_tokens(), integration.effective_colour(""), None, "X") == plain


def test_an_explicit_colour_wins_and_the_kit_fills_an_empty_one(kit):
	kit["kit.colour"] = lambda: "#0a7d5a"
	assert integration.effective_colour("") == "#0a7d5a"
	assert integration.effective_colour("#112233") == "#112233"


def test_an_invalid_or_failing_kit_colour_is_ignored(kit):
	def boom():
		raise RuntimeError("no settings")

	kit["kit.bad"], kit["kit.none"], kit["kit.boom"], kit["kit.good"] = (
		lambda: "red",
		lambda: None,
		boom,
		lambda: "#336699",
	)
	assert integration.effective_colour("") == "#336699"
	kit.clear()
	kit["kit.bad"] = lambda: "javascript:1"
	assert integration.effective_colour("") is None


def test_a_dark_kit_colour_is_still_made_readable(kit):
	kit["kit.night"] = lambda: "#101030"
	result = tokens.apply_brand(tokens.default_tokens(), integration.effective_colour(""), None, "X")
	assert tokens.contrast(result["light"]["brand"], result["light"]["surface"]) >= tokens.AA


def test_the_hook_lookup_that_raises_gives_no_colour(frappe):
	def broken(name):
		raise RuntimeError("hooks")

	frappe.get_hooks = broken
	try:
		assert integration.effective_colour("") is None
	finally:
		del frappe.get_hooks


def test_every_call_site_goes_through_effective_colour():
	for path in ("notify/send.py", "online_booking/preview.py", "reports/printing.py"):
		assert "effective_colour(" in (PACKAGE / path).read_text(encoding="utf-8"), path
	render = (PACKAGE / "pages/render.py").read_text(encoding="utf-8")
	assert "effective_colour" not in render and "brand_colour" not in render  # pages: the site theme (PR2)
	assert "brand_colour," not in (PACKAGE / "notify/send.py").read_text(encoding="utf-8").replace(
		"effective_colour(settings.brand_colour),", ""
	)


def settings(frappe, **values):
	frappe.docs[("Booking Settings", "Booking Settings")] = types.SimpleNamespace(**values)
	frappe._ = lambda text, lang=None: {"uk": "Запис онлайн"}.get(lang, text)


def test_the_menu_entry_follows_the_public_route_and_is_none_while_off(frappe):
	settings(frappe, enabled=0, public_route="book", allow_indexing=1)
	assert integration.kit_contribution("uk") is None
	settings(frappe, enabled=1, public_route="/reserve/", allow_indexing=0)
	assert integration.kit_contribution("uk") == {
		"label": "Запис онлайн",
		"path": "/reserve",
		"indexable": False,
	}
	settings(frappe, enabled=1, public_route="", allow_indexing=1)
	assert (
		integration.kit_contribution("en")["path"] == "/book" and integration.kit_contribution()["indexable"]
	)


def test_the_hook_is_declared():
	from foss_booking import hooks

	assert hooks.website_kit_partners == "foss_booking.integration.kit_contribution"


def test_the_website_cache_is_cleared_only_when_the_link_changes(frappe, monkeypatch):
	calls = []
	utils = types.ModuleType("frappe.website.utils")
	utils.clear_website_cache = lambda: calls.append(1)
	monkeypatch.setitem(__import__("sys").modules, "frappe.website", types.ModuleType("frappe.website"))
	monkeypatch.setitem(__import__("sys").modules, "frappe.website.utils", utils)
	from foss_booking import install

	menu = []
	monkeypatch.setattr(install, "sync_menu_entry", lambda *args: menu.append(args))
	doc = BookingSettings(enabled=1, public_route="reserve", _before=BookingSettings(public_route="/book/"))
	doc.on_update()
	assert not calls and not menu
	for field in ("enabled", "public_route", "allow_indexing"):
		doc._changed = {field: True}
		doc.on_update()
	assert len(calls) == 3
	doc._changed = {"contact_email": True, "business_name": True}  # unrelated fields: no new clear
	doc.on_update()
	assert len(calls) == 3
	assert menu == [(1, "reserve", "book")] * 2  # the menu entry follows the switch and the route only


def test_a_fresh_install_turns_the_lead_on_only_with_erpnext(frappe, monkeypatch):
	frappe.docs[("Booking Settings", "Booking Settings")] = doc = BookingSettings(
		languages_offered=[1], default_language="en", business_time_zone="UTC", reminder_offsets=[1]
	)
	for present, expected in ((False, None), (True, 1)):
		doc.create_lead = None
		monkeypatch.setattr(install, "erpnext_installed", lambda present=present: present)
		install.ensure_settings()
		assert doc.create_lead == expected
