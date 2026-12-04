import frappe
from frappe import _
from frappe.model.document import Document

from foss_booking.rules import RuleError, check_overrides, check_windows, check_zone, parse_time
from foss_booking.schedule.resolve import MSG_CHOOSE_TARGET, PRODUCT, check_scopes
from foss_booking.utils import rule_errors


class BookingAvailabilitySchedule(Document):
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		# Frappe fills an empty Time with the current time before validate; note the rows that came in blank.
		self.flags.blank_times = {
			(table, index)
			for table in ("weekly", "overrides")
			for index, row in enumerate(self.get(table) or [])
			if not row.get("from_time") or not row.get("to_time")
		}

	def times(self, table, index, row):
		"""The (start, end) of a row, None for a row that came in blank."""
		if (table, index) in self.flags.blank_times:
			return None, None
		return parse_time(row.from_time), parse_time(row.to_time)

	def check_scope(self):
		"""The rows of "Applies to" and the default flag (see `schedule/resolve.py`): no duplicate, no product or group
		of another schedule, at most one default; the database has a unique key as the backstop for a race."""
		for row in self.applies_to:
			row.target = row.product if row.scope_type == PRODUCT else row.item_group
			if not row.target:
				raise RuleError(MSG_CHOOSE_TARGET)
		elsewhere = {
			(row.scope_type, row.target): row.parent
			for row in frappe.get_all(
				"Booking Schedule Scope",
				filters={"parenttype": "Booking Availability Schedule", "parent": ["!=", self.name or ""]},
				fields=["parent", "scope_type", "target"],
			)
		}
		other_default = None
		if self.default_for_all:
			other_default = frappe.db.get_value(
				"Booking Availability Schedule",
				{"default_for_all": 1, "name": ["!=", self.name or ""]},
				"name",
			)
		check_scopes(
			[(row.scope_type, row.target) for row in self.applies_to],
			elsewhere,
			"erpnext" in frappe.get_installed_apps(),
			bool(self.default_for_all),
			other_default,
		)

	def validate(self):
		for row in self.overrides:
			if row.unavailable:  # Frappe fills an empty Time with the current time; a closed day has none
				row.from_time = row.to_time = None
		with rule_errors():
			check_zone(self.time_zone)
			if self.applies_to or self.default_for_all:  # a Release 1 schedule has neither: nothing is read
				self.check_scope()
			check_windows(
				[(row.weekday, *self.times("weekly", i, row)) for i, row in enumerate(self.weekly)],
				day_label=_,
			)
			check_overrides(
				[
					(str(row.date), row.unavailable, *self.times("overrides", i, row))
					for i, row in enumerate(self.overrides)
				]
			)
