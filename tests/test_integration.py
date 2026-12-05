"""The hook that ties the app to website_kit (the entry for its sitemap) and the menu entry (no site)."""

import types

from strings import PACKAGE

from foss_booking import install, integration
from foss_booking.online_booking.doctype.booking_settings.booking_settings import BookingSettings


def test_no_page_mail_or_print_reads_a_brand_colour_any_more():
	assert not hasattr(integration, "effective_colour")  # the kit colour hook is gone (PR2)
	for path in ("pages/render.py", "notify/send.py", "reports/printing.py", "online_booking/preview.py"):
		assert "brand_colour" not in (PACKAGE / path).read_text(encoding="utf-8"), path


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
