import frappe
from frappe.model.document import Document

from foss_booking.booking_core.logic import OPEN
from foss_booking.engine.rental import MSG_ITEM_USED, MSG_MODE_LOCKED, RentalError, check_product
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
	def check_rental(self):
		"""The rental fields (the shared rules of `engine/rental.py`), approval by the owner, one Item for one rental
		service, and no change of the mode while there are open bookings."""
		check_minutes(label(self, "slot_step_minutes"), self.slot_step_minutes, positive=True, cell=True)
		for name in ("buffer_before", "buffer_after"):
			check_minutes(label(self, name), self.get(name), cell=True)
		self.rental_min_hours = self.rental_min_hours or 1
		# the buffers that apply are the ones of the specialist's row when it has them (`Context.buffers`)
		pairs = [(self.buffer_before, self.buffer_after)] + [
			(row.get("buffer_before") or self.buffer_before, row.get("buffer_after") or self.buffer_after)
			for row in self.specialists
		]
		for before, after in pairs:
			check_product(
				self.assignment,
				self.rental_min_hours,
				self.rental_max_hours,
				self.slot_step_minutes,
				before,
				after,
			)
		self.confirm_mode = "Owner approves"
		self.duration_minutes = (
			self.rental_min_hours * 60
		)  # the engine's rules need one; a rental has its own length
		if (
			self.item_doctype
			and self.item
			and frappe.db.exists(
				"Booking Event Type",
				{
					"booking_mode": "Rental",
					"item_doctype": self.item_doctype,
					"item": self.item,
					"name": ["!=", self.name or ""],
				},
			)
		):
			raise RentalError("item_used", MSG_ITEM_USED, item=self.item)

	def check_mode_unchanged(self):
		"""`booking_mode` is fixed while open bookings exist: they were made for the other mode."""
		before = self.get_doc_before_save()
		if self.is_new() or before is None or before.booking_mode == self.booking_mode:
			return
		if frappe.db.exists("Booking", {"event_type": self.name, "status": ["in", list(OPEN)]}):
			raise RentalError("mode_locked", MSG_MODE_LOCKED)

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
			self.check_mode_unchanged()
			if self.booking_mode == "Rental":
				self.check_rental()
			check_limits({name: self.get(name) for name in LIMITS}, lambda name: label(self, name))
			check_money(self.price, self.deposit_amount)
			check_url(self.video_link)
			if self.booking_mode != "Rental":  # a rental has no fixed duration and may last days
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


@frappe.whitelist()
def working_hours_in_effect(event_type):
	"""For the Desk line "Working hours in effect": per unit of a rental service the schedule it uses and where that
	comes from (`unit`, `product`, `group`, `default`, `none` = round the clock). Read only."""
	frappe.has_permission("Booking Event Type", "read", event_type, throw=True)
	from foss_booking.schedule.lookup import resolved

	event = frappe.get_doc("Booking Event Type", event_type)
	if event.booking_mode != "Rental":
		return []
	lines = []
	for row in event.specialists:
		if not frappe.has_permission("Booking Specialist", "read", row.specialist):
			continue  # what the user may not read is not shown
		person = frappe.get_doc("Booking Specialist", row.specialist)
		schedule, source, group = resolved(person, event)
		if person.kind != "Resource":
			source = "person"  # a person's schedule is the one chosen on the person
		if schedule and not frappe.has_permission("Booking Availability Schedule", "read", schedule):
			schedule = None
		lines.append(
			{"unit": person.title or person.name, "schedule": schedule, "source": source, "group": group}
		)
	return lines
