"""Booking Event Type -> Booking Offer, Booking Specialist -> Booking Resource (before the model sync).

The DocTypes, the role, the reports and the dashboard chart are renamed with Frappe's `rename_doc` (it moves the table,
the child rows, the Link and Dynamic Link values, Custom DocPerm, User Permission and version history); the columns are
renamed in place (`RENAME COLUMN` keeps the data and the unique key of the cells), the old index names are dropped (the
model sync and `ensure_schema` make the new ones) and the few stored names (child rows, scope type, a field of Booking
Settings, the registry of the demo data, the default texts of the mails) are rewritten. Safe to run again: every step
looks at what is still old. One Item may have only one Offer from now on, so duplicates stop the patch with a message
before anything is changed.
"""

import json
import re
from contextlib import contextmanager

import frappe

DOCTYPES = (
	("Booking Event Type Specialist", "Booking Offer Resource"),
	("Booking Event Type Question", "Booking Offer Question"),
	("Booking Event Type", "Booking Offer"),
	("Booking Specialist Row", "Booking Resource Row"),
	("Booking Specialist Connection", "Booking Resource Connection"),
	("Booking Specialist", "Booking Resource"),
)
# (table, old column, new column)
COLUMNS = (
	("Booking", "event_type", "offer"),
	("Booking", "specialist", "resource"),
	("Booking Calendar Connection", "specialist", "resource"),
	("Booking Offer Resource", "specialist", "resource"),
	("Booking Resource Row", "specialist", "resource"),
	("Booking Slot Cell", "specialist", "resource"),
	("Booking Schedule Scope", "product", "offer"),
)
# (child table, old parentfield, new parentfield)
PARENTFIELDS = (
	("Booking Offer Resource", "specialists", "resources"),
	("Booking Resource Row", "specialist_rows", "resource_rows"),
)
OLD_INDEXES = (
	("Booking", "event_type_start_utc_index"),
	("Booking", "specialist_start_utc_index"),
	("Booking Resource Row", "specialist_parent_index"),
)
# (doctype of the record, old name, new name); the source of a chart is renamed first
RECORDS = (
	("Role", "Booking Specialist", "Booking Resource"),
	("Report", "Load by Specialist", "Load by Resource"),
	("Dashboard Chart Source", "Bookings by Specialist", "Bookings by Resource"),
	("Dashboard Chart", "Bookings by Specialist", "Bookings by Resource"),
)
# the label lines of the default mail texts, with the placeholder under its new name (the old name keeps working)
LABELS = (
	(re.compile(r"Specialist: \{\{[ \t]*specialist[ \t]*\}\}"), "Resource: {{ resource }}"),
	(re.compile(r"Специалист: \{\{[ \t]*specialist[ \t]*\}\}"), "Мастер или техника: {{ resource }}"),
	(re.compile(r"Спеціаліст: \{\{[ \t]*specialist[ \t]*\}\}"), "Майстер або техніка: {{ resource }}"),
)
REGISTRY = "foss_booking_demo"


@contextmanager
def _no_developer_mode():
	"""With developer mode on, `rename_doc` saves every DocType that links to the old one and writes its JSON file
	into the app: that would overwrite the new files with the old field names."""
	before = frappe.conf.get("developer_mode")
	frappe.conf.developer_mode = 0
	try:
		yield
	finally:
		frappe.conf.developer_mode = before


def _rename(doctype, old, new):
	from frappe.model.rename_doc import rename_doc

	if frappe.db.exists(doctype, old):
		if frappe.db.exists(doctype, new):  # both exist (a half-made site): the new one is the target
			rename_doc(
				doctype,
				old,
				new,
				merge=doctype != "DocType",
				force=True,
				show_alert=False,
				rebuild_search=False,
			)
		else:
			rename_doc(doctype, old, new, force=True, show_alert=False, rebuild_search=False)


def _check_items():
	"""One Item, one Offer: refuse to go on while two Offers share an Item (the unique key would fail later)."""
	if not frappe.db.table_exists("Booking Event Type"):
		return
	frappe.db.sql("update `tabBooking Event Type` set item = null where item = ''")
	twice = frappe.db.sql(
		"""select item, group_concat(name order by name separator ', ') from `tabBooking Event Type`
		where item is not null group by item having count(*) > 1""",
	)
	if twice:
		lines = "; ".join(f"{item}: {names}" for item, names in twice)
		frappe.throw(
			"One Item may have only one booking offer. Clear the Item of all but one of these services "
			f"(Booking Event Type), then run the migration again. {lines}"
		)


def _rename_columns():
	for doctype, old, new in COLUMNS:
		table = f"tab{doctype}"
		if (
			frappe.db.table_exists(doctype)
			and frappe.db.has_column(doctype, old)
			and not frappe.db.has_column(doctype, new)
		):
			frappe.db.sql_ddl(f"alter table `{table}` rename column `{old}` to `{new}`")
	for doctype, name in OLD_INDEXES:
		if frappe.db.sql(
			"""select 1 from information_schema.statistics
			where table_schema = database() and table_name = %s and index_name = %s limit 1""",
			(f"tab{doctype}", name),
		):
			frappe.db.sql_ddl(f"alter table `tab{doctype}` drop index `{name}`")


def _rewrite_stored_names():
	for doctype, old, new in PARENTFIELDS:
		frappe.db.sql(
			f"update `tab{doctype}` set parentfield = %s where parentfield = %s",
			(new, old),
		)
	frappe.db.sql("update `tabBooking Schedule Scope` set scope_type = 'Offer' where scope_type = 'Product'")
	frappe.db.sql(
		"update tabSingles set field = 'notify_resource' where doctype = 'Booking Settings' and field = 'notify_specialist'"
	)
	frappe.db.sql(
		"update `tabProperty Setter` set field_name = 'resource' where field_name = 'specialist' "
		"and doc_type like 'Booking%'"
	)


def _rewrite_registry():
	"""The demo registry keeps the names it made under the doctype names."""
	raw = frappe.db.get_value("DefaultValue", {"defkey": REGISTRY, "parent": "__global"}, "defvalue")
	if not raw:
		return
	registry = json.loads(raw)
	names = registry.get("names", {})
	for old, new in (("Booking Event Type", "Booking Offer"), ("Booking Specialist", "Booking Resource")):
		if old in names:
			names[new] = names.pop(old) + names.get(new, [])
	frappe.db.set_global(REGISTRY, json.dumps(registry))


def _rewrite_mail_texts():
	"""A text of the Booking Settings that still holds the default label line gets the new wording; any other text
	of the owner is left as it is (`{{ specialist }}` still works there)."""
	if not frappe.db.table_exists("Booking Email Text"):
		return
	for name, subject, body in frappe.db.sql("select name, subject, body from `tabBooking Email Text`"):
		values = {}
		for field, text in (("subject", subject or ""), ("body", body or "")):
			new = text
			for pattern, label in LABELS:
				new = pattern.sub(label, new)
			if new != text:
				values[field] = new
		if values:
			frappe.db.set_value("Booking Email Text", name, values, update_modified=False)


def execute():
	_check_items()
	with _no_developer_mode():
		for old, new in DOCTYPES:
			_rename("DocType", old, new)
		frappe.db.commit()
		for doctype, old, new in RECORDS:
			_rename(doctype, old, new)
	_rename_columns()
	_rewrite_stored_names()
	_rewrite_registry()
	_rewrite_mail_texts()
	frappe.clear_cache()
