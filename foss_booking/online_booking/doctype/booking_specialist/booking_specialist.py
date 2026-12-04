import frappe
from frappe.model.document import Document

from foss_booking.rules import (
	MAX_CAPACITY,
	check_minutes,
	check_schedule_chosen,
	check_specialist_seats,
	check_time_off,
	parse_datetime,
)
from foss_booking.utils import label, prepare_slug, rule_errors


class BookingSpecialist(Document):
	def before_naming(self):
		prepare_slug(self)

	def validate(self):
		prepare_slug(self)
		with rule_errors():
			check_schedule_chosen(self.schedule, self.kind)
			check_minutes(label(self, "capacity"), self.capacity, positive=True, maximum=MAX_CAPACITY)
			check_specialist_seats(
				self.name, self.capacity, [] if self.is_new() else self.collective_services()
			)
			check_time_off(
				[
					(parse_datetime(row.from_datetime), parse_datetime(row.to_datetime))
					for row in self.time_off
				]
			)

	def collective_services(self):
		"""The collective services this specialist belongs to."""
		parents = frappe.get_all(
			"Booking Event Type Specialist",
			filters={"specialist": self.name},
			pluck="parent",
			parent_doctype="Booking Event Type",
		)
		if not parents:
			return []
		return frappe.get_all(
			"Booking Event Type", filters={"name": ["in", parents], "assignment": "Collective"}, pluck="name"
		)
