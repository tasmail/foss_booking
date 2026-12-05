"""Fill `Booking.item` (from the Offer) and `Booking.employee` (from the Resource) of the bookings made before the two
fields existed, so the Connections of an Item and of an Employee count them too. Only empty values are filled; an
Offer without an Item and a Resource without an Employee leave them empty. Safe to run again."""

import frappe

ITEM = """update `tabBooking` b join `tabBooking Offer` o on o.name = b.offer
	set b.item = o.item
	where ifnull(b.item, '') = '' and ifnull(o.item, '') != ''"""
EMPLOYEE = """update `tabBooking` b join `tabBooking Resource` r on r.name = b.resource
	set b.employee = r.employee
	where ifnull(b.employee, '') = '' and ifnull(r.employee, '') != ''"""


def execute():
	frappe.db.sql(ITEM)
	frappe.db.sql(EMPLOYEE)
