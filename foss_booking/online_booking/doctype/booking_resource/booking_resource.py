import frappe
from frappe.model.document import Document

from foss_booking.rules import (
	MAX_CAPACITY,
	check_minutes,
	check_resource_seats,
	check_schedule_chosen,
	check_time_off,
	parse_datetime,
)
from foss_booking.utils import label, prepare_slug, rule_errors


class BookingResource(Document):
	def before_naming(self):
		prepare_slug(self)

	def validate(self):
		prepare_slug(self)
		with rule_errors():
			check_schedule_chosen(self.schedule, self.kind)
			check_minutes(label(self, "capacity"), self.capacity, positive=True, maximum=MAX_CAPACITY)
			check_resource_seats(
				self.name, self.capacity, [] if self.is_new() else self.collective_services()
			)
			check_time_off(
				[
					(parse_datetime(row.from_datetime), parse_datetime(row.to_datetime))
					for row in self.time_off
				]
			)

	def collective_services(self):
		"""The collective services this resource belongs to."""
		parents = frappe.get_all(
			"Booking Offer Resource",
			filters={"resource": self.name},
			pluck="parent",
			parent_doctype="Booking Offer",
		)
		if not parents:
			return []
		return frappe.get_all(
			"Booking Offer", filters={"name": ["in", parents], "assignment": "Collective"}, pluck="name"
		)
