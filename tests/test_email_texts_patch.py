"""The patch `email_texts_to_templates` on a fake database: edited rows become Email Templates, unedited, blank and
unknown rows do not, an existing template is kept, and the old DocType with everything on it is removed."""

from helpers import Row

from foss_booking.default_texts import TEXTS
from foss_booking.notify import templates
from foss_booking.patches import email_texts_to_templates as patch

ROWS = [
	{"kind": "confirmation", "language": "en", "subject": "Mine", "body": "Hi {{ specialist }}"},
	{
		"kind": "reminder",
		"language": "uk",
		"subject": TEXTS["uk"]["reminder"][0],
		"body": TEXTS["uk"]["reminder"][1],
	},
	{"kind": "cancelled", "language": "ru", "subject": "", "body": "x"},
	{"kind": "owner_update", "language": "ru", "subject": "Edited", "body": "Edited"},  # its template exists
	{"kind": "newsletter", "language": "en", "subject": "S", "body": "B"},
	{"kind": "reminder", "language": "de", "subject": "S", "body": "B"},
]


def fake_db(frappe, monkeypatch, table=True):
	calls = []
	db = frappe.db
	monkeypatch.setattr(db, "table_exists", lambda name: table and name == patch.TABLE, raising=False)
	monkeypatch.setattr(db, "sql", lambda query, *a, **k: [Row(r) for r in ROWS], raising=False)
	monkeypatch.setattr(
		db,
		"exists",
		lambda doctype, name=None: doctype == "Email Template" and name == "Booking: owner_update (ru)",
	)
	monkeypatch.setattr(
		db, "delete", lambda doctype, filters: calls.append(("delete", doctype, filters)), raising=False
	)
	monkeypatch.setattr(db, "sql_ddl", lambda query: calls.append(("ddl", query)), raising=False)
	monkeypatch.setattr(db, "commit", lambda: None, raising=False)
	monkeypatch.setattr(frappe, "delete_doc", lambda *a, **k: calls.append(("delete_doc", *a)), raising=False)
	return calls


def test_only_the_edited_rows_become_templates_and_the_old_doctype_goes(frappe, monkeypatch):
	calls = fake_db(frappe, monkeypatch)
	patch.execute()
	made = [row for row in frappe.inserted if row.get("doctype") == "Email Template"]
	assert [row["name"] for row in made] == ["Booking: confirmation (en)"]
	assert (made[0]["subject"], made[0]["response_html"]) == templates.build(
		"confirmation", "en", "Mine", "Hi {{ specialist }}"
	)
	assert made[0]["use_html"] == 1
	assert ("delete_doc", "DocType", patch.TABLE) in calls
	assert ("ddl", f"drop table if exists `tab{patch.TABLE}`") in calls
	for doctype, field in (
		("Property Setter", "doc_type"),
		("Custom Field", "dt"),
		("Custom DocPerm", "parent"),
	):
		assert ("delete", doctype, {field: patch.TABLE}) in calls


def test_a_second_run_without_the_table_only_removes_what_is_left(frappe, monkeypatch):
	calls = fake_db(frappe, monkeypatch, table=False)
	patch.execute()
	assert not frappe.inserted and ("delete_doc", "DocType", patch.TABLE) in calls
