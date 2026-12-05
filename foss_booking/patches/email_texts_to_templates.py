"""The mail texts move from the table "Booking Email Text" of Booking Settings to Email Template records (plan f).

A row the owner edited (its subject or body differs from the shipped text of its kind and language) becomes the
Email Template "Booking: <kind> (<language>)" with the owner's words kept as they were typed (escaped into HTML, the
placeholders unchanged, the old names of `rules.PLACEHOLDER_ALIASES` still filled) and the booking summary and buttons around them. A row that
equals the shipped text, or has an empty subject or body (never used: the shipped text was sent), is not copied: the
installer creates the shipped template after the migration. An Email Template that already exists is never touched.
Then the table, its DocType and its Property Setters, Custom Fields and Custom DocPerms are removed. Runs again
without effect.
"""

import frappe

from foss_booking.notify import templates
from foss_booking.rules import KINDS, LANGUAGES

TABLE = "Booking Email Text"


def execute():
	if frappe.db.table_exists(TABLE):
		rows = frappe.db.sql(
			f"select kind, language, subject, body from `tab{TABLE}` order by idx", as_dict=True
		)
		for row in rows:
			if row.kind not in KINDS or row.language not in LANGUAGES:
				continue
			if not templates.is_edited(row.kind, row.language, row.subject, row.body):
				continue
			name = templates.template_name(row.kind, row.language)
			if frappe.db.exists("Email Template", name):
				continue
			subject, html = templates.build(row.kind, row.language, row.subject, row.body)
			frappe.get_doc(
				{
					"doctype": "Email Template",
					"name": name,
					"subject": subject,
					"use_html": 1,
					"response_html": html,
				}
			).insert(ignore_permissions=True)
		frappe.db.commit()
	# Frappe does not remove a DocType whose files are gone on every version: remove it and what hangs on it here
	for doctype, field in (
		("Property Setter", "doc_type"),
		("Custom Field", "dt"),
		("Custom DocPerm", "parent"),
	):
		frappe.db.delete(doctype, {field: TABLE})
	frappe.delete_doc("DocType", TABLE, force=True, ignore_missing=True, ignore_permissions=True)
	frappe.db.sql_ddl(f"drop table if exists `tab{TABLE}`")
