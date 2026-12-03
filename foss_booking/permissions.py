"""Who sees what in the Desk: Booking Manager and System Manager see everything; a Booking Specialist sees the
records of the specialists linked to their own user (plan 1.2, roles). Guests have no DocType permission at all."""

import frappe

MANAGERS = {"Booking Manager", "System Manager"}


def _is_manager(user):
	return bool(MANAGERS & set(frappe.get_roles(user)))


def own_specialists(user):
	return frappe.get_all("Booking Specialist", filters={"user": user}, pluck="name")


def own_schedules(user):
	return [
		name
		for name in frappe.get_all("Booking Specialist", filters={"user": user}, pluck="schedule")
		if name
	]


def booking_condition(names, escape):
	"""SQL condition: the booking is of one of the specialists `names`, directly or as a participant row."""
	if not names:
		return "1=0"
	quoted = ", ".join(escape(name) for name in names)
	return (
		f"(`tabBooking`.`specialist` in ({quoted}) or exists (select 1 from `tabBooking Specialist Row` r "
		f"where r.`parent` = `tabBooking`.`name` and r.`specialist` in ({quoted})))"
	)


def booking_query_conditions(user=None):
	user = user or frappe.session.user
	if _is_manager(user):
		return ""
	return booking_condition(own_specialists(user), frappe.db.escape)


def specialist_query_conditions(user=None):
	user = user or frappe.session.user
	if _is_manager(user):
		return ""
	return f"`tabBooking Specialist`.`user` = {frappe.db.escape(user)}"


def schedule_query_conditions(user=None):
	user = user or frappe.session.user
	if _is_manager(user):
		return ""
	names = own_schedules(user)
	if not names:
		return "1=0"
	return f"`tabBooking Availability Schedule`.`name` in ({', '.join(frappe.db.escape(n) for n in names)})"


def has_booking_permission(doc, ptype=None, user=None, debug=False):
	"""False for a booking of someone else; None leaves the decision to the role permissions."""
	user = user or frappe.session.user
	if _is_manager(user):
		return None
	names = set(own_specialists(user))
	mine = {doc.get("specialist")} | {row.specialist for row in doc.get("specialist_rows") or []}
	return None if names & mine else False


def has_specialist_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if _is_manager(user):
		return None
	return None if doc.get("user") == user else False


def has_schedule_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if _is_manager(user):
		return None
	return None if doc.get("name") in own_schedules(user) else False
