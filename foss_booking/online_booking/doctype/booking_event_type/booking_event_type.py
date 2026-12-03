import frappe
from frappe.model.document import Document

from foss_booking.rules import (
	LIMITS,
	check_limits,
	check_minutes,
	check_money,
	check_service_rules,
	check_team,
	check_url,
)
from foss_booking.utils import label, prepare_slug, rule_errors

# Rule fields left empty on a new service take the default of Booking Settings (field of the service -> setting).
INHERITED = {
	"slot_step_minutes": "slot_step_minutes",
	"buffer_before": "buffer_before",
	"buffer_after": "buffer_after",
	"min_notice_minutes": "min_notice_minutes",
	"horizon_days": "horizon_days",
	"daily_limit": "daily_limit",
	"cancel_cutoff_hours": "cancel_cutoff_hours",
	"reschedule_cutoff_hours": "reschedule_cutoff_hours",
}


class BookingEventType(Document):
	def before_naming(self):
		prepare_slug(self)

	def validate(self):
		prepare_slug(self)
		route = frappe.db.get_single_value("Booking Settings", "public_route") or "book"
		self.route = f"{route}/{self.slug}"
		if self.is_new():
			for field, setting in INHERITED.items():
				if self.get(field) is None:
					self.set(field, frappe.db.get_single_value("Booking Settings", setting))
		with rule_errors():
			check_limits({name: self.get(name) for name in LIMITS}, lambda name: label(self, name))
			check_money(self.price, self.deposit_amount)
			check_url(self.video_link)
			check_service_rules(
				self.duration_minutes,
				self.slot_step_minutes,
				self.buffer_before,
				self.buffer_after,
				{
					"duration": label(self, "duration_minutes"),
					"step": label(self, "slot_step_minutes"),
					"buffer_before": label(self, "buffer_before"),
					"buffer_after": label(self, "buffer_after"),
				},
			)
			for row in self.specialists:
				check_limits({name: row.get(name) for name in LIMITS}, lambda name, row=row: label(row, name))
				for field in ("buffer_before", "buffer_after"):
					check_minutes(label(row, field), row.get(field), cell=True)
			check_team(
				self.assignment,
				[
					(row.specialist, frappe.db.get_value("Booking Specialist", row.specialist, "capacity"))
					for row in self.specialists
				],
				published=bool(self.is_published),
			)
