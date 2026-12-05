"""The saved views and Report Builder reports of a site that ran the first version of `rename_to_offer_and_resource`
(it missed the `[field, doctype]` columns, `order_by` and the `group_by` dict of a Report view, the settings still in
the cache and the DocType names inside the reports). Runs the rewrite of that patch again; on a site the patch has just
migrated it finds nothing left to change."""

import frappe

from foss_booking.patches.rename_to_offer_and_resource import _follow_field_renames


def execute():
	_follow_field_renames()
	frappe.clear_cache()
