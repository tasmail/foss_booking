"""The database side of `resolve`: reads the rows, the item and its groups, and gives the schedule a unit uses."""

import frappe

from foss_booking.schedule import resolve as pure


def _erpnext():
	return "erpnext" in frappe.get_installed_apps()


def _chain(event):
	"""The item group of the product's item and its parents (soft: empty without ERPNext or without an item)."""
	if not (_erpnext() and event.item_doctype == "Item" and event.item):
		return []
	group = frappe.db.get_value("Item", event.item, "item_group")
	return pure.group_chain(group, lambda name: frappe.db.get_value("Item Group", name, "parent_item_group"))


def resolved(person, event):
	"""`(schedule name or None, source, group)` for a unit and a product. The query is made only for a Resource of a
	Rental service without a schedule of its own, so every other unit costs nothing extra."""
	resolvable = person.kind == "Resource" and event.booking_mode == "Rental"
	if person.schedule or not resolvable:
		return pure.resolve(person.schedule, False, event.name, (), (), None)
	rows = frappe.get_all(
		"Booking Schedule Scope",
		filters={"parenttype": "Booking Availability Schedule"},
		fields=["parent", "scope_type", "target"],
	)
	default = frappe.db.get_value("Booking Availability Schedule", {"default_for_all": 1}, "name")
	return pure.resolve(
		None,
		True,
		event.name,
		[(row.parent, row.scope_type, row.target) for row in rows],
		_chain(event),
		default,
	)


def schedule_name(person, event):
	return resolved(person, event)[0]
