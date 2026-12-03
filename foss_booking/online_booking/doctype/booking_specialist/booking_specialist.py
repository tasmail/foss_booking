from frappe.model.document import Document

from foss_booking.rules import check_minutes, check_schedule_chosen, check_time_off, parse_datetime
from foss_booking.utils import label, prepare_slug, rule_errors


class BookingSpecialist(Document):
	def before_naming(self):
		prepare_slug(self)

	def validate(self):
		with rule_errors():
			check_schedule_chosen(self.schedule)
			check_minutes(label(self, "capacity"), self.capacity, positive=True)
			check_time_off(
				[
					(parse_datetime(row.from_datetime), parse_datetime(row.to_datetime))
					for row in self.time_off
				]
			)
