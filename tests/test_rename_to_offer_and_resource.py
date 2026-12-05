"""PR1: the earlier names are gone from the code, the rename patch matches the DocType files, one Item has one Offer,
the old placeholder of the mail texts still works and the reply address has its chain."""

import json
import re
import types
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
	"pages/logic.py": ('OLD_RESOURCE_PARAM = "specialist"', "the old `specialist`", "OLD_RESOURCE_PARAM"),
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
	from mail_sample import render_template

	from foss_booking.notify import templates

	assert "specialist" not in rules.PLACEHOLDERS and "resource" in rules.PLACEHOLDERS
	context = templates.context("reminder", {"resource": "<b>Olena</b>"})
	old = "{{ " + next(iter(rules.PLACEHOLDER_ALIASES)) + " }}|{{ resource }}"
	_subject, html = templates.render("S", old, context, render_template)
	assert html == "&lt;b&gt;Olena&lt;/b&gt;|&lt;b&gt;Olena&lt;/b&gt;"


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


# --- the patch body, with a fake database -------------------------------------------------------------------


class FakeDb:
	def __init__(self, tables=(), columns=(), indexes=(), existing=(), duplicates=()):
		self.tables, self.columns, self.indexes = set(tables), set(columns), set(indexes)
		self.existing, self.duplicates = set(existing), list(duplicates)
		self.sqls, self.ddl, self.globals = [], [], {}

	def table_exists(self, doctype):
		return doctype in self.tables

	def has_column(self, doctype, column):
		return (doctype, column) in self.columns

	def exists(self, doctype, name):
		return (doctype, name) in self.existing

	def sql(self, query, values=None):
		self.sqls.append((" ".join(query.split()), values))
		if "group by item having" in query:
			return self.duplicates
		if "information_schema.statistics" in query:
			return [(1,)] if values[1] in self.indexes else []
		return []

	def sql_ddl(self, query):
		self.ddl.append(query)

	def commit(self):
		pass

	def get_value(self, *args, **kwargs):
		return None

	def set_global(self, key, value):
		self.globals[key] = value


@pytest.fixture
def fake(frappe, monkeypatch):
	db = FakeDb()
	monkeypatch.setattr(frappe, "db", db)
	monkeypatch.setattr(frappe, "conf", types.SimpleNamespace(get=lambda key: None), raising=False)
	monkeypatch.setattr(frappe, "clear_cache", lambda *a, **k: None, raising=False)
	monkeypatch.setattr(
		frappe,
		"throw",
		lambda message, exc=None: (_ for _ in ()).throw((exc or frappe.ValidationError)(message)),
	)
	return db


def writes(db):
	return [q for q, _ in db.sqls if q.startswith(("update", "delete", "insert"))]


def test_two_offers_with_one_item_stop_the_patch_before_anything_is_written(fake, frappe, monkeypatch):
	fake.tables = {"Booking Event Type"}
	fake.duplicates = [("CRANE", "crane-a, crane-b")]
	renamed = []
	monkeypatch.setattr(patch, "_rename", lambda *args: renamed.append(args))
	with pytest.raises(frappe.ValidationError) as caught:
		patch.execute()
	assert "crane-a, crane-b" in str(caught.value) and "Nothing was changed" in str(caught.value)
	assert "previous version" in str(caught.value) and "in the database" in str(caught.value)
	assert renamed == [] and writes(fake) == []
	fake.duplicates = []
	patch._check_items()
	assert any("set item = null where item = ''" in q for q in writes(fake))
	fake.tables = set()
	fake.sqls.clear()
	patch._check_items()
	assert fake.sqls == []  # a site that never had the old table


def test_the_patch_renames_the_doctypes_first_then_the_records_then_the_columns(fake, monkeypatch):
	order = []
	monkeypatch.setattr(patch, "_check_items", lambda: order.append("check"))
	monkeypatch.setattr(patch, "_rename", lambda doctype, old, new: order.append((doctype, new)))
	for name in ("_rename_columns", "_rewrite_stored_names", "_follow_field_renames", "_rewrite_registry"):
		monkeypatch.setattr(patch, name, lambda name=name: order.append(name))
	monkeypatch.setattr(patch, "_rewrite_mail_texts", lambda: order.append("_rewrite_mail_texts"))
	patch.execute()
	assert order[0] == "check"
	assert [x for x in order if isinstance(x, tuple)][:6] == [("DocType", new) for _o, new in patch.DOCTYPES]
	assert order.index(("Role", "Booking Resource")) < order.index("_rename_columns")
	assert order[-4:] == [
		"_rewrite_stored_names",
		"_follow_field_renames",
		"_rewrite_registry",
		"_rewrite_mail_texts",
	]


def test_the_stored_names_are_rewritten_in_the_right_direction(fake):
	patch._rewrite_stored_names()
	text = " ".join(q for q, _ in fake.sqls)
	assert "set scope_type = 'Offer' where scope_type = 'Product'" in text
	assert "set fail_policy = 'Hide the resource' where fail_policy = 'Hide the specialist'" in text
	assert "set field = 'notify_resource'" in text and "field = 'notify_specialist'" in text
	pairs = [v for q, v in fake.sqls if "set parentfield" in q]
	assert pairs == [("resources", "specialists"), ("resource_rows", "specialist_rows")]


def test_a_column_is_renamed_only_when_the_old_one_is_there_and_the_new_one_is_not(fake):
	fake.tables = {"Booking", "Booking Slot Cell"}
	fake.columns = {("Booking", "event_type"), ("Booking", "specialist"), ("Booking Slot Cell", "specialist")}
	fake.columns.add(("Booking Slot Cell", "resource"))  # done before
	fake.indexes = {"event_type_start_utc_index"}
	patch._rename_columns()
	assert fake.ddl == [
		"alter table `tabBooking` rename column `event_type` to `offer`",
		"alter table `tabBooking` rename column `specialist` to `resource`",
		"alter table `tabBooking` drop index `event_type_start_utc_index`",
	]


def test_a_doctype_that_exists_under_both_names_is_refused_and_a_record_is_merged(fake, frappe, monkeypatch):
	calls = []
	module = types.ModuleType("frappe.model.rename_doc")
	module.rename_doc = lambda *args, **kwargs: calls.append((args, kwargs))
	monkeypatch.setitem(__import__("sys").modules, "frappe.model.rename_doc", module)
	fake.existing = {
		("DocType", "Booking Event Type"),
		("DocType", "Booking Offer"),
		("Role", "A"),
		("Role", "B"),
	}
	with pytest.raises(frappe.ValidationError):
		patch._rename("DocType", "Booking Event Type", "Booking Offer")
	patch._rename("Role", "A", "B")
	assert calls[0][1]["merge"] is True
	fake.existing = {("Role", "A")}
	patch._rename("Role", "A", "B")
	assert "merge" not in calls[1][1]
	patch._rename("Role", "Gone", "B")
	assert len(calls) == 2


def test_the_reports_and_property_setters_follow_every_renamed_field(fake, monkeypatch):
	import sys

	seen = []
	module = types.ModuleType("frappe.model.utils.rename_field")
	for name in ("update_users_report_view_settings", "update_property_setters"):
		setattr(module, name, lambda d, o, n, name=name: seen.append((name, d, o, n)))
	monkeypatch.setitem(sys.modules, "frappe.model.utils.rename_field", module)
	synced = types.ModuleType("frappe.model.utils.user_settings")
	synced.sync_user_settings = lambda: fake.sqls.append(("sync", None))
	monkeypatch.setitem(sys.modules, "frappe.model.utils.user_settings", synced)
	users, reports = [], []
	monkeypatch.setattr(patch, "_follow_user_settings", lambda *args: users.append(args))
	monkeypatch.setattr(patch, "_follow_reports", lambda *args: reports.append(args))
	patch._follow_field_renames()
	assert fake.sqls[0] == ("sync", None)  # the cached settings reach the database before they are rewritten
	assert {(d, o, n) for _name, d, o, n in seen} == set(patch.COLUMNS) | set(patch.FIELDS)
	assert {name for name, *_ in seen} == {
		"update_users_report_view_settings",
		"update_property_setters",
	}
	assert set(users) == set(patch.COLUMNS) | set(patch.FIELDS)
	moved = [v for q, v in fake.sqls if "update ignore `__UserSettings`" in q]
	assert moved[0] == ("Booking Offer Resource", "Booking Event Type Specialist")
	texts = [(q, v) for q, v in fake.sqls if "set data = replace(" in q]
	assert texts[0][1][:2] == ("`tabBooking Event Type Specialist`", "`tabBooking Offer Resource`")
	assert set(reports) == set(patch.COLUMNS) | set(patch.FIELDS)
	in_reports = [v for q, v in fake.sqls if q.startswith("update tabReport set json = replace(")]
	guard = "where report_type = 'Report Builder' and ifnull(is_standard, 'No') = 'No'"
	assert all(
		q.endswith(guard) for q, _v in fake.sqls if q.startswith("update tabReport set json = replace(")
	)
	assert in_reports[0] == (
		"`tabBooking Event Type Specialist`",
		"`tabBooking Offer Resource`",
		'"Booking Event Type Specialist"',
		'"Booking Offer Resource"',
	)
	assert [v[2] for v in in_reports] == [f'"{old}"' for old, _new in patch.DOCTYPES]


def test_a_saved_view_follows_the_renamed_field_in_filters_fields_and_sort():
	view = {
		"filters": [["Booking", "event_type", "=", "x"], ["Booking", "status", "=", "Confirmed"]],
		"fields": ["`tabBooking`.`event_type`", "`tabBooking`.`name`", "event_type"],
		"sort_by": "`tabBooking`.`event_type`",
	}
	assert patch._renamed_in_view(view, "Booking", "event_type", "offer")
	assert view == {
		"filters": [["Booking", "offer", "=", "x"], ["Booking", "status", "=", "Confirmed"]],
		"fields": ["`tabBooking`.`offer`", "`tabBooking`.`name`", "offer"],
		"sort_by": "`tabBooking`.`offer`",
	}
	assert not patch._renamed_in_view(
		{"filters": [["Other", "event_type", "=", "x"]]}, "Booking", "event_type", "offer"
	)


def test_a_saved_report_view_follows_the_renamed_field_in_pairs_order_by_and_group_by():
	view = {
		"fields": [["event_type", "Booking"], ["name", "Booking"], ["event_type", "Other"]],
		"order_by": "`tabBooking`.`event_type` desc, `tabBooking`.`name` desc",
		"group_by": {"group_by": "`tabBooking`.`event_type`", "aggregate_function": "count"},
	}
	assert patch._renamed_in_view(view, "Booking", "event_type", "offer")
	assert view == {
		"fields": [["offer", "Booking"], ["name", "Booking"], ["event_type", "Other"]],
		"order_by": "`tabBooking`.`offer` desc, `tabBooking`.`name` desc",
		"group_by": {"group_by": "`tabBooking`.`offer`", "aggregate_function": "count"},
	}
	assert not patch._renamed_in_view(view, "Booking", "event_type", "offer")  # a second run changes nothing
	other = {"order_by": "`tabBooking`.`event_type_x` desc", "group_by": None}
	assert not patch._renamed_in_view(other, "Booking", "event_type", "offer")
	assert not patch._renamed_in_view(
		{"filters": [{"fieldname": "event_type", "value": 1}]}, "Booking", "event_type", "offer"
	)


def test_a_report_builder_report_is_rewritten_with_its_fields_kept(fake, monkeypatch):
	report = {
		"fields": [["specialist", "Booking"]],
		"order_by": "`tabBooking`.`specialist` asc",
		"page_length": 20,
	}
	rows = [
		("r1", "Booking", json.dumps(report)),
		("r2", "Booking", json.dumps({"fields": [["name", "Booking"]]})),
	]
	monkeypatch.setattr(fake, "sql", lambda q, v=None: fake.sqls.append((" ".join(q.split()), v)) or rows)
	patch._follow_reports("Booking", "specialist", "resource")
	select = fake.sqls[0]
	assert "ref_doctype = %s" not in select[0] and select[1] == ("%specialist%",)
	assert "ifnull(is_standard, 'No') = 'No'" in select[0]
	updates = [v for q, v in fake.sqls if q.startswith("update tabReport")]
	assert [name for _data, name in updates] == ["r1"]
	assert json.loads(updates[0][0]) == {
		"fields": [["resource", "Booking"]],
		"order_by": "`tabBooking`.`resource` asc",
		"page_length": 20,
	}


def test_a_report_of_the_parent_follows_a_renamed_field_of_its_child_table(fake, monkeypatch):
	report = {
		"fields": [["name", "Booking"], ["specialist", "Booking Resource Row"]],
		"filters": [["Booking Resource Row", "specialist", "=", "a"]],
		"order_by": "specialist desc",  # a plain name belongs to the report's own DocType: left alone
		"page_length": 50,
	}
	rows = [("r1", "Booking", json.dumps(report))]
	monkeypatch.setattr(fake, "sql", lambda q, v=None: fake.sqls.append((" ".join(q.split()), v)) or rows)
	patch._follow_reports("Booking Resource Row", "specialist", "resource")
	data, name = next(v for q, v in fake.sqls if q.startswith("update tabReport"))
	assert name == "r1" and json.loads(data) == {
		"fields": [["name", "Booking"], ["resource", "Booking Resource Row"]],
		"filters": [["Booking Resource Row", "resource", "=", "a"]],
		"order_by": "specialist desc",
		"page_length": 50,
	}


def test_frappe_update_reports_is_not_used_it_drops_the_fields_of_a_report():
	source = (PACKAGE / PATCH).read_text(encoding="utf-8")
	assert not re.search(r"import[^\n]*\bupdate_reports\b|\bupdate_reports\(", source)


def test_offers_without_an_item_are_not_duplicates(fake, monkeypatch):
	"""The duplicate check groups by Item; empty Items (null or '') are not one shared Item."""
	fake.tables = {"Booking Event Type"}
	offers = [("a", ""), ("b", ""), ("c", None), ("d", "CRANE")]

	def sql(query, values=None):
		fake.sqls.append((" ".join(query.split()), values))
		if "group by item having" not in query:
			return []
		kept = [item for _name, item in offers if item is not None and ("item != ''" not in query or item)]
		return [(item, "...") for item in set(kept) if kept.count(item) > 1]

	monkeypatch.setattr(fake, "sql", sql)
	patch._check_items()  # does not throw
	assert any("set item = null where item = ''" in q for q in writes(fake))


def test_the_follow_up_patch_runs_the_rewrite_again_after_the_rename(monkeypatch):
	from foss_booking.patches import follow_renames_in_saved_views as follow_up

	text = (PACKAGE / "patches.txt").read_text(encoding="utf-8").split("[post_model_sync]")[0].split()
	first = text.index("foss_booking.patches.rename_to_offer_and_resource")
	assert text[first + 1] == "foss_booking.patches.follow_renames_in_saved_views"
	calls = []
	monkeypatch.setattr(follow_up, "_follow_field_renames", lambda: calls.append("follow"))
	monkeypatch.setattr(follow_up.frappe, "clear_cache", lambda *a, **k: calls.append("clear"), raising=False)
	follow_up.execute()
	assert calls == ["follow", "clear"]


def test_the_saved_views_of_a_user_are_rewritten_once(fake, frappe, monkeypatch):
	import json

	data = json.dumps({"List": {"filters": [["Booking", "specialist", "=", "a"]], "fields": []}, "other": 1})
	monkeypatch.setattr(
		fake, "sql", lambda q, v=None: fake.sqls.append((" ".join(q.split()), v)) or [("u", data)]
	)
	cache = types.SimpleNamespace(hset=lambda *args: fake.globals.update({args[1]: args[2]}))
	monkeypatch.setattr(frappe, "cache", cache, raising=False)
	patch._follow_user_settings("Booking", "specialist", "resource")
	update = next(v for q, v in fake.sqls if q.startswith("update `__UserSettings` set data"))
	assert json.loads(update[0])["List"]["filters"] == [["Booking", "resource", "=", "a"]]
	assert update[1:] == ("Booking", "u") and fake.globals == {"Booking::u": None}


def test_the_mail_label_rewrite_and_the_demo_registry(fake, monkeypatch):
	fake.tables = {"Booking Email Text"}
	rows = [("a", "S", "x\nSpecialist: {{ specialist }}."), ("b", "S", "own {{ specialist }}")]
	monkeypatch.setattr(fake, "sql", lambda query, values=None: rows)
	saved = {}
	monkeypatch.setattr(
		patch.frappe.db, "set_value", lambda *a, **k: saved.update({a[1]: a[2]}), raising=False
	)
	patch._rewrite_mail_texts()
	assert saved == {"a": {"body": "x\nResource: {{ resource }}."}}


def test_the_booker_mail_replies_to_the_offer_address_first(frappe):
	assert content.mail_reply_to(content.BOOKER, "o@example.com", "s@example.com") == "o@example.com"
	assert content.mail_reply_to(content.BOOKER, "", "s@example.com") == "s@example.com"
	assert content.mail_reply_to(content.STAFF, "o@example.com", "s@example.com") is None
	source = (PACKAGE / "notify/send.py").read_text(encoding="utf-8")
	assert "content.mail_reply_to(audience, event.contact_email, settings.contact_email)" in source
	assert "reply_to = content.mail_reply_to(" in source


def test_an_old_link_or_form_with_the_old_resource_name_still_preselects(frappe):
	from foss_booking.pages import logic

	assert logic.resource_param({"resource": "a", "specialist": "b"}) == "a"
	assert logic.resource_param({"specialist": "b"}) == "b"
	assert logic.resource_param({}) is None
