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
# renamed fields that hold no column of their own (a table field, a field of a Single)
FIELDS = (
	("Booking Offer", "specialists", "resources"),
	("Booking", "specialist_rows", "resource_rows"),
	("Booking Settings", "notify_specialist", "notify_resource"),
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
	(re.compile(r"Специалист: \{\{[ \t]*specialist[ \t]*\}\}"), "Ресурс: {{ resource }}"),
	(re.compile(r"Спеціаліст: \{\{[ \t]*specialist[ \t]*\}\}"), "Ресурс: {{ resource }}"),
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
	"""Rename one record. A DocType whose new name exists already cannot be merged: stop with a clear message (the
	database is a half-migrated copy; restore the backup). Other records (role, report, chart) are merged."""
	from frappe.model.rename_doc import rename_doc

	if not frappe.db.exists(doctype, old):
		return
	if frappe.db.exists(doctype, new):
		if doctype == "DocType":
			frappe.throw(
				f"Both {old} and {new} exist as DocTypes. Restore the backup made before the update."
			)
		rename_doc(doctype, old, new, merge=True, force=True, show_alert=False, rebuild_search=False)
	else:
		rename_doc(doctype, old, new, force=True, show_alert=False, rebuild_search=False)


def _check_items():
	"""One Item, one Offer: refuse to go on while two Offers share an Item (the unique key would fail later). This
	runs before anything is written, so a refusal leaves the database as it was."""
	if not frappe.db.table_exists("Booking Event Type"):
		return
	twice = frappe.db.sql(
		"""select item, group_concat(name order by name separator ', ') from `tabBooking Event Type`
		where item is not null and item != '' group by item having count(*) > 1""",
	)
	if twice:
		lines = "; ".join(f"{item}: {names}" for item, names in twice)
		frappe.throw(
			"One Item may have only one booking offer, but these services (Booking Event Type) share an Item. "
			"Nothing was changed. Clear the Item of all but one of them in the previous version of the app, "
			"before updating (this form no longer opens after the update), or in the database "
			f"(update `tabBooking Event Type` set item = null where name = ...), then migrate again. {lines}"
		)
	frappe.db.sql("update `tabBooking Event Type` set item = null where item = ''")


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
		"update `tabBooking Calendar Connection` set fail_policy = 'Hide the resource' "
		"where fail_policy = 'Hide the specialist'"
	)


def _renamed_in_view(view, doctype, old, new, plain=True):
	"""One saved view (`List`, `Report`, ...) or Report Builder report with the field `old` of `doctype` named `new`:
	the filters (`[doctype, field, condition, value]`), the fields (`` `tabDoctype`.`field` ``, a plain name or a
	`[field, doctype]` pair), the sort (`sort_by`, the SQL `order_by` such as `` `tabBooking`.`offer` desc``) and the
	grouping (a string or the `group_by` of a dict). A plain name is matched only with `plain` (a view of `doctype`
	itself)."""
	changed = False
	for row in view.get("filters") or []:
		if isinstance(row, list) and len(row) > 1 and row[0] == doctype and row[1] == old:
			row[1] = new
			changed = True
	qualified = (f"`tab{doctype}`.`{old}`", f"{doctype}.{old}")
	names = (old, *qualified) if plain else qualified
	fields = view.get("fields") or []
	for index, field in enumerate(fields):
		if isinstance(field, str) and field in names:
			fields[index] = field.replace(old, new)
			changed = True
		elif isinstance(field, list) and field[:2] == [old, doctype]:
			fields[index] = [new, doctype, *field[2:]]
			changed = True
	for key in ("sort_by", "order_by", "group_by"):
		holder, name = (view.get(key), "group_by") if isinstance(view.get(key), dict) else (view, key)
		value = holder.get(name)
		if isinstance(value, str):
			head, space, tail = value.partition(" ")
			if head in names:
				holder[name] = head.replace(old, new) + space + tail
				changed = True
	return changed


def _follow_user_settings(doctype, old, new):
	"""The saved list, report and calendar views of the users (`__UserSettings`). Frappe's own helper does not match
	any row (its LIKE pattern is quoted twice), so the rows are read and rewritten here."""
	rows = frappe.db.sql(
		"select user, data from `__UserSettings` where doctype = %s and data like %s",
		(doctype, f"%{old}%"),
	)
	for user, data in rows:
		settings = json.loads(data or "{}")
		changed = False
		for view in settings.values():
			if isinstance(view, dict) and _renamed_in_view(view, doctype, old, new):
				changed = True
		if changed:
			frappe.db.sql(
				"update `__UserSettings` set data = %s where doctype = %s and user = %s",
				(json.dumps(settings), doctype, user),
			)
			frappe.cache.hset("_user_settings", f"{doctype}::{user}", None)


def _follow_reports(doctype, old, new):
	"""The Report Builder reports (their JSON has the shape of a saved Report view), also a report of the parent with
	a column or filter of the child table `doctype`. Frappe's `update_reports` is not used: it knows only the older
	`columns` format and writes a report it matches back without its `fields`, `order_by` and `group_by`."""
	rows = frappe.db.sql(
		"""select name, ref_doctype, json from tabReport
		where report_type = 'Report Builder' and ifnull(is_standard, 'No') = 'No' and json like %s""",
		(f"%{old}%",),
	)
	for name, ref_doctype, data in rows:
		report = json.loads(data or "{}")
		if isinstance(report, dict) and _renamed_in_view(
			report, doctype, old, new, plain=ref_doctype == doctype
		):
			frappe.db.sql("update tabReport set json = %s where name = %s", (json.dumps(report), name))


def _follow_field_renames():
	"""What `rename_field` does besides the column: saved list filters, columns and sorting of the users, Report
	Builder reports, Property Setters and `insert_after` of Custom Fields. The settings of the renamed DocTypes move
	to the new DocType name first and the DocType names in the reports are rewritten (the rows of a view of a DocType
	whose own fields were not renamed stay as they are). Safe to run again: it looks only at what is still old."""
	from frappe.model.utils.rename_field import update_property_setters, update_users_report_view_settings
	from frappe.model.utils.user_settings import sync_user_settings

	sync_user_settings()  # the settings that live only in the cache yet, before they are rewritten
	for old, new in DOCTYPES:
		tokens = (f"`tab{old}`", f"`tab{new}`", f'"{old}"', f'"{new}"')
		frappe.db.sql("update ignore `__UserSettings` set doctype = %s where doctype = %s", (new, old))
		frappe.db.sql(
			"update `__UserSettings` set data = replace(replace(data, %s, %s), %s, %s) where doctype = %s",
			(*tokens, new),
		)
		frappe.db.sql(
			"""update tabReport set json = replace(replace(json, %s, %s), %s, %s)
			where report_type = 'Report Builder' and ifnull(is_standard, 'No') = 'No'""",
			tokens,
		)
	for doctype, old, new in (*COLUMNS, *FIELDS):
		_follow_reports(doctype, old, new)
		update_users_report_view_settings(doctype, old, new)
		update_property_setters(doctype, old, new)
		_follow_user_settings(doctype, old, new)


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
	"""In every stored mail text (the owner's edited ones too) the label line `Specialist: {{ specialist }}` of the
	default texts, in the three languages, becomes `Resource: {{ resource }}` in that language's word. Any other
	use of `{{ specialist }}` is left as it is (the alias still fills it)."""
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
	_follow_field_renames()
	_rewrite_registry()
	_rewrite_mail_texts()
	frappe.clear_cache()
