"""PR5: rental and booking lines on Quotation and Sales Order. The pure rules (`orders_logic`), the Custom Fields, the
hooks and the hold in the caller's transaction; the database side is the integration scenarios `oa` - `oe`."""

import csv
import json
from datetime import date, datetime, timedelta, timezone

import strings

from foss_booking import install, orders_logic


def read(path):
	return (strings.PACKAGE / path).read_text(encoding="utf-8")


# --- the period of a line ----------------------------------------------------------------------------------------


def test_a_line_takes_its_own_start_and_end_else_the_documents():
	head = (datetime(2027, 3, 1, 9), datetime(2027, 3, 1, 17))
	assert orders_logic.line_period(*head, None, None) == head
	own = (datetime(2027, 3, 1, 13), datetime(2027, 3, 1, 15))
	assert orders_logic.line_period(*head, *own) == own
	assert orders_logic.line_period(*head, None, own[1]) == (head[0], own[1])
	assert orders_logic.line_period(None, None, None, None) == (None, None)


def test_the_header_of_an_order_made_from_line_periods_spans_them():
	periods = [
		(datetime(2027, 3, 2, 9), datetime(2027, 3, 2, 12)),
		(datetime(2027, 3, 1, 13), datetime(2027, 3, 1, 15)),
		(datetime(2027, 3, 5, 8), None),  # incomplete: ignored
	]
	assert orders_logic.header_from_lines(periods) == (datetime(2027, 3, 1, 13), datetime(2027, 3, 2, 12))
	assert orders_logic.header_from_lines([(None, None)]) == (None, None)


def test_a_booking_fits_its_line_only_with_the_same_offer_period_and_unit_asked_for():
	start, end = datetime(2027, 3, 1, 7), datetime(2027, 3, 1, 9)
	booking = {"offer": "crane", "resource": "crane-1", "start_utc": start, "end_utc": end}
	assert orders_logic.booking_fits(booking, "crane", start, end, None)
	assert orders_logic.booking_fits(booking, "crane", start, end, "crane-1")
	assert not orders_logic.booking_fits(
		booking, "crane", start, end, "crane-2"
	)  # the manager picked another unit
	assert not orders_logic.booking_fits(booking, "crane", start, end + timedelta(hours=1), None)  # moved
	assert not orders_logic.booking_fits(booking, "hall", start, end, None)  # another Item on the line


def test_a_quotation_holds_until_the_end_of_its_valid_till_day():
	def to_utc(naive):
		return naive - timedelta(hours=2)  # Kyiv in winter

	assert orders_logic.quotation_hold_end(date(2027, 3, 1), to_utc) == datetime(2027, 3, 1, 22)
	assert orders_logic.quotation_hold_end(datetime(2027, 3, 1, 10), to_utc) == datetime(2027, 3, 1, 22)
	assert orders_logic.quotation_hold_end(None, to_utc) is None  # no validity: held until released


def test_update_items_is_checked_against_the_booking_not_an_earlier_state():
	"""ERPNext saves the changed lines before the document, so the check compares each line with its Booking."""
	source = read("orders.py")
	body = source[source.index("def after_submit_change") : source.index("__all__")]
	assert "rules.booking_fits(" in body and "flt(row.qty) != _quantity(offer, minutes)" in body
	assert '"not in", [row.name for row in doc.get("items")]' in body  # a removed line
	assert body.index('if not rows and not doc.get("rental_start")') < body.index("frappe.db.get_value")


# --- the Custom Fields -------------------------------------------------------------------------------------------


def test_the_period_fields_show_and_are_required_only_with_a_rental_line():
	fields = install.order_fields()
	assert set(fields) == {"Quotation", "Sales Order", "Quotation Item", "Sales Order Item"}
	for doctype in ("Quotation", "Sales Order"):
		by = {f["fieldname"]: f for f in fields[doctype]}
		assert set(by) == {"rental_period_section", "rental_start", "rental_period_column", "rental_end"}
		for name in ("rental_period_section", "rental_start", "rental_end"):
			assert by[name]["depends_on"] == "eval:(doc.items||[]).some(r => r.is_bookable)"
		assert "r.is_bookable && !r.rental_start" in by["rental_start"]["mandatory_depends_on"]
		assert "mandatory_depends_on" not in by["rental_end"] and not by["rental_start"].get("reqd")
	for doctype in ("Quotation Item", "Sales Order Item"):
		by = {f["fieldname"]: f for f in fields[doctype]}
		assert by["is_bookable"]["hidden"] and by["is_bookable"]["fieldtype"] == "Check"
		assert by["rental_section"]["depends_on"] == "eval:doc.is_bookable"
		assert by["booking_resource"]["options"] == "Booking Resource" and not by["booking_resource"].get(
			"no_copy"
		)
		assert by["booking"]["no_copy"] and by["booking"]["read_only"]  # an amended document holds again
		assert (
			"quotation_item" not in by
		)  # ERPNext's own field links the Sales Order line to its quotation line
	assert all(
		f["module"] == "Online Booking" for rows in fields.values() for f in rows
	)  # removed on uninstall


def test_install_and_migrate_add_the_fields_and_the_lost_reasons():
	source = read("install.py")
	for hook in ("def after_install", "def after_migrate"):
		body = source[source.index(hook) :].split("\n\n\n")[0]
		assert "ensure_order_fields()" in body and "ensure_lost_reasons()" in body
	assert "create_custom_fields(order_fields(), update=True)" in source


def test_the_booking_keeps_the_links_of_its_order_line():
	meta = json.loads(read("online_booking/doctype/booking/booking.json"))
	by = {f["fieldname"]: f for f in meta["fields"]}
	assert by["quotation"]["fieldtype"] == "Link" and by["quotation"]["options"] == "Quotation"
	for name in ("quotation", "quotation_item", "sales_order_item"):
		assert by[name]["read_only"] and by[name]["no_copy"] and name in meta["field_order"]
	assert "Order line" in by["source"]["options"].split("\n")


# --- hooks, form script, hold ------------------------------------------------------------------------------------


def test_the_hooks_of_quotation_and_sales_order():
	from foss_booking import hooks as app_hooks

	hooks = read("hooks.py")
	for doctype in ("Quotation", "Sales Order"):
		events = app_hooks.doc_events[doctype]
		for event, target in (
			("before_validate", "orders.before_validate"),
			("before_save", "orders.hold_lines"),
			("before_submit", "orders.hold_lines"),
			("on_submit", "orders.on_submit"),
			("on_cancel", "orders.release_all"),
			("on_trash", "orders.release_all"),
			("on_update_after_submit", "orders.after_submit_change"),
		):
			found = events[event] if isinstance(events[event], list) else [events[event]]
			assert found[0] == f"foss_booking.{target}", (doctype, event)  # the shop's hooks run after these
	assert "ignore_links_on_delete" not in hooks  # Frappe keeps protecting everything a Booking links to
	assert '"foss_booking.orders.clear_item_offers"' in hooks
	assert (
		'"Quotation": "public/js/rental_order.js"' in hooks
		and '"Sales Order": "public/js/rental_order.js"' in hooks
	)


def test_the_desk_translates_the_description_of_every_datetime_field():
	"""Frappe appends the time zone to a Datetime description before it translates it, so no row matched (the rental
	period of a Sales Order showed English text on a Ukrainian Desk): the Desk loads a patch for the control."""
	assert '"/assets/foss_booking/js/datetime_description.js"' in read("hooks.py")
	assert (strings.PACKAGE / "public" / "js" / "datetime_description.js").is_file()
	assert "Applies to every rental line that has no period of its own." in {
		f.get("description") for f in install.order_fields()["Sales Order"]
	}


def test_quantity_and_delivery_date_are_set_before_the_controller_validates():
	source = read("orders.py")
	body = source[source.index("def before_validate") : source.index("def _linked")]
	assert "row.qty = _quantity(offer, minutes)" in body and "row.delivery_date = getdate(start" in body
	assert body.index("if not _touches_bookings(doc, offers):") < body.index(
		"for row in"
	)  # nothing else first
	assert 'doc.get("order_type") != "Shopping Cart"' in source  # the cart is the shop flow (PR6)


def test_an_overlap_is_a_409_with_the_period_and_the_unit():
	source = read("orders.py")
	assert "class PeriodTaken(frappe.ValidationError):" in source and "http_status_code = 409" in source
	assert "frappe.throw(text, PeriodTaken" in source


def test_the_form_script_marks_rental_lines_and_limits_the_unit():
	script = read("public/js/rental_order.js")
	assert "foss_booking.orders.rental_items" in script and '"is_bookable"' in script
	assert 'frm.set_query("booking_resource", "items"' in script
	assert "if (!window.foss_booking_rental_order)" in script  # one file for two doctypes, handlers once


def test_the_hold_runs_in_the_callers_transaction_under_a_savepoint_and_never_commits():
	source = read("booking_core/hold.py")
	code = source.split('"""', 2)[2]  # the module text after its docstring
	assert "frappe.db.savepoint(SAVEPOINT)" in code and "frappe.db.rollback(save_point=SAVEPOINT)" in code
	assert "commit()" not in code and "unit_of_work" not in code
	assert '"Order line", "Desk"' in code  # source and channel of an order's Booking
	assert "raise Busy from exc" in code  # a deadlock rolled everything back: the save must fail
	assert "frappe.db.rollback()" not in code
	assert "cells.short_lock_wait(0)" in code and "except (SlotTaken, Busy):" in code  # never waits on a cell


def test_no_own_sales_order_is_made_any_more():
	assert not (strings.PACKAGE / "booking_core" / "order.py").exists()
	core = read("booking_core/service.py")
	approve = core[core.index("def approve_booking") : core.index("# --- cancel, mark, reschedule")]
	assert "order.finalize" not in approve and "booking_core import cells, erp, logic\n" in core


def test_the_period_in_a_refusal_is_the_one_date_format_of_the_texts_without_seconds():
	"""The refusal printed `02-08-2027 09:00:00` (the user's Datetime format, seconds, no zone): it now reads like a
	mail, in the business zone and the language of the user."""
	start = datetime(2027, 8, 2, 6, 0, tzinfo=timezone.utc)  # 09:00 in Kyiv (UTC+3 in summer)
	assert orders_logic.shown(start, "Europe/Kyiv", "en") == "Monday, 2 August 2027, 09:00 (Kyiv, UTC+3)"
	assert orders_logic.shown(start, "Europe/Kyiv", "uk") == "понеділок, 2 серпня 2027, 09:00 (Київ, UTC+3)"
	assert (
		orders_logic.shown(start, "Europe/Kyiv", "ru") == "понедельник, 2 августа 2027, 09:00 (Киев, UTC+3)"
	)
	assert orders_logic.shown(start, "UTC", "en-GB") == "Monday, 2 August 2027, 06:00 (UTC)"
	assert orders_logic.shown(start, "Europe/Kyiv", "de") == orders_logic.shown(start, "Europe/Kyiv", "en")
	assert orders_logic.shown(start, "Europe/Kyiv", None) == orders_logic.shown(start, "Europe/Kyiv", "en")
	assert ":00:00" not in orders_logic.shown(start, "Europe/Kyiv", "en")


def test_the_refusals_use_that_format_with_the_business_zone_and_the_user_language():
	code = read("orders.py")
	body = code[code.index("def _shown") : code.index("def _period")]
	assert "rules.shown(instant, zone, frappe.local.lang)" in body and "business_time_zone" in body
	assert "format_datetime" not in code


def test_every_new_text_is_translated():
	texts = {
		orders_logic.MSG_PERIOD_REQUIRED,
		orders_logic.MSG_RESOURCE_BUSY,
		orders_logic.MSG_NO_FREE_UNIT,
		orders_logic.MSG_CANCEL_AND_AMEND,
		orders_logic.MSG_CART_PERIOD,
		"From quotation",
		"Order line",
		"Rental period",
		"Period not available",
		"Declined",
		"Cancelled by customer",
	}
	for rows in install.order_fields().values():
		texts |= {f.get(key) for f in rows for key in ("label", "description")} - {None}
	for language in ("uk", "ru"):
		with open(
			strings.PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline=""
		) as handle:
			table = {row[0]: row[1] for row in csv.reader(handle)}
		for text in texts:
			assert table.get(text, "").strip() and table[text] != text, (language, text)
			for name in ("{row}", "{resource}", "{item}", "{start}", "{end}"):
				assert (name in text) == (name in table[text]), (language, text)


def test_an_order_hold_is_never_approved_in_the_booking_desk():
	script = read("online_booking/doctype/booking/booking.js")
	assert 'frm.doc.source !== "Order line"' in script
	core = read("booking_core/service.py")
	approve = core[core.index("def approve_booking") : core.index("# --- cancel, mark, reschedule")]
	assert 'if source == "Order line":' in approve and "raise BookingError(MSG_NO_APPROVAL)" in approve


def test_the_unit_search_works_for_a_seller_and_the_form_asks_once():
	source = read("orders.py")
	body = source[source.index("def offer_units") : source.index("# --- helpers")]
	assert 'frappe.has_permission(order, "write")' in body and "frappe.get_all(" in body
	script = read("public/js/rental_order.js")
	assert 'query: "foss_booking.orders.offer_units"' in script
	assert (
		"pending ||" in script and "pending = null; // a failed call is asked again" in script
	)  # one request per page


def test_no_global_translation_of_erpnext_words():
	for language in ("uk", "ru"):
		with open(
			strings.PACKAGE / "translations" / f"{language}.csv", encoding="utf-8", newline=""
		) as handle:
			keys = {row[0] for row in csv.reader(handle) if row}
		assert not keys & {"Quotation", "Order", "Sales Order"}, language


def test_lost_reasons_are_seeded_once_and_a_quotation_gets_a_validity():
	install_source = read("install.py")
	assert 'frappe.db.get_default("foss_booking_lost_reasons_seeded")' in install_source
	source = read("orders.py")
	assert (
		"doc.valid_till = _default_valid_till(doc)" in source
		and '"CRM Settings", "default_valid_till"' in source
	)


def test_release_survives_a_deleted_link_and_a_lock_wait_is_busy():
	code = read("booking_core/hold.py")
	assert "doc.flags.ignore_links = True" in code
	assert "except frappe.QueryTimeoutError as exc:\n\t\t\traise Busy from exc" in code


def test_the_unit_search_refuses_a_user_who_may_not_write_the_order(frappe, monkeypatch):
	"""`offer_units` run with the frappe stub (its source alone: the module needs a site to import): no write right on
	the order -> PermissionError and no query; with it -> the Offer's units."""
	import ast

	import pytest

	tree = ast.parse(read("orders.py"))
	function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "offer_units")
	function.decorator_list = []
	scope = {"frappe": frappe}
	exec(compile(ast.Module(body=[function], type_ignores=[]), "orders.py", "exec"), scope)  # noqa: S102 - our own source
	scope["item_offers"] = lambda: {"CRANE": {"offer": "crane", "resources": ["crane-1"]}}
	offer_units = scope["offer_units"]
	rights = {}
	monkeypatch.setattr(frappe, "parse_json", lambda value: value, raising=False)
	monkeypatch.setattr(
		frappe, "has_permission", lambda doctype, ptype: rights.get((doctype, ptype), False), raising=False
	)
	asked = []
	monkeypatch.setattr(
		frappe, "get_all", lambda doctype, **kwargs: asked.append(kwargs) or [["crane-1", "Crane 1"]]
	)
	args = ("Booking Resource", "", "name", 0, 20, {"item_code": "CRANE", "doctype": "Sales Order"})
	with pytest.raises(frappe.PermissionError):
		offer_units(*args)
	assert asked == []
	rights[("Sales Order", "write")] = True
	assert offer_units(*args) == [["crane-1", "Crane 1"]]
	assert asked[0]["filters"] == {"name": ["in", ["crane-1"]]}
	with pytest.raises(frappe.PermissionError):  # only the two order doctypes
		offer_units("Booking Resource", "", "name", 0, 20, {"item_code": "CRANE", "doctype": "Item"})
