"""Who sees what in the Desk: Booking Manager and System Manager see everything; a Booking Resource sees the
records of the resources linked to their own user (plan 1.2, roles). Guests have no DocType permission at all."""

import frappe

MANAGERS = {"Booking Manager", "System Manager"}


def _is_manager(user):
	return bool(MANAGERS & set(frappe.get_roles(user)))


def own_resources(user):
	return frappe.get_all("Booking Resource", filters={"user": user}, pluck="name")


def own_schedules(user):
	return [
		name for name in frappe.get_all("Booking Resource", filters={"user": user}, pluck="schedule") if name
	]


def booking_condition(names, escape):
	"""SQL condition: the booking is of one of the resources `names`, directly or as a participant row."""
	if not names:
		return "1=0"
	quoted = ", ".join(escape(name) for name in names)
	return (
		f"(`tabBooking`.`resource` in ({quoted}) or exists (select 1 from `tabBooking Resource Row` r "
		f"where r.`parent` = `tabBooking`.`name` and r.`resource` in ({quoted})))"
	)


def booking_query_conditions(user=None):
	user = user or frappe.session.user
	if _is_manager(user):
		return ""
	return booking_condition(own_resources(user), frappe.db.escape)


def resource_query_conditions(user=None):
	user = user or frappe.session.user
	if _is_manager(user):
		return ""
	return f"`tabBooking Resource`.`user` = {frappe.db.escape(user)}"


def schedule_query_conditions(user=None):
	user = user or frappe.session.user
	if _is_manager(user):
		return ""
	names = own_schedules(user)
	if not names:
		return "1=0"
	return f"`tabBooking Availability Schedule`.`name` in ({', '.join(frappe.db.escape(n) for n in names)})"


def has_booking_permission(doc, ptype=None, user=None, debug=False):
	"""False for a booking of someone else; True leaves the decision to the role permissions (a hook can only refuse).

	True, not None: Frappe 16 reads a hook that returns None as a refusal."""
	user = user or frappe.session.user
	if _is_manager(user):
		return True
	names = set(own_resources(user))
	mine = {doc.get("resource")} | {row.resource for row in doc.get("resource_rows") or []}
	return bool(names & mine)


def has_resource_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if _is_manager(user):
		return True
	return doc.get("user") == user


def has_schedule_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if _is_manager(user):
		return True
	return doc.get("name") in own_schedules(user)
