import frappe
from frappe.model.document import Document

from foss_booking.booking_core.logic import OPEN
from foss_booking.engine.rental import (
	MSG_ITEM_REQUIRED,
	MSG_ITEM_STOCK,
	MSG_ITEM_USED,
	MSG_MODE_LOCKED,
	RentalError,
	check_product,
)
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


class BookingOffer(Document):
	def check_rental(self):
		"""The rental fields (the shared rules of `engine/rental.py`) and approval by the owner."""
		check_minutes(label(self, "slot_step_minutes"), self.slot_step_minutes, positive=True, cell=True)
		for name in ("buffer_before", "buffer_after"):
			check_minutes(label(self, name), self.get(name), cell=True)
		self.rental_min_hours = self.rental_min_hours or 1
		# the buffers that apply are the ones of the resource's row when it has them (`Context.buffers`)
		pairs = [(self.buffer_before, self.buffer_after)] + [
			(row.get("buffer_before") or self.buffer_before, row.get("buffer_after") or self.buffer_after)
			for row in self.resources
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

	def check_item_unique(self):
		"""One Item belongs to one Offer only (the unique key of `item` is the last word; this gives the clear message
		and names the Offer that holds the Item)."""
		if not self.item:
			return
		other = frappe.db.get_value(
			"Booking Offer", {"item": self.item, "name": ["!=", self.name or ""]}, "name"
		)
		if other:
			raise RentalError("item_used", MSG_ITEM_USED, item=self.item, offer=other)

	def check_rental_item(self):
		"""A rental Offer rents out exactly one Item, and that Item is not kept in stock."""
		if not self.item:
			raise RentalError("item_required", MSG_ITEM_REQUIRED)
		if frappe.db.get_value("Item", self.item, "is_stock_item"):
			raise RentalError("item_stock", MSG_ITEM_STOCK, item=self.item)

	def check_mode_unchanged(self):
		"""`booking_mode` is fixed while open bookings exist: they were made for the other mode."""
		before = self.get_doc_before_save()
		if self.is_new() or before is None or before.booking_mode == self.booking_mode:
			return
		if frappe.db.exists("Booking", {"offer": self.name, "status": ["in", list(OPEN)]}):
			raise RentalError("mode_locked", MSG_MODE_LOCKED)

	def before_naming(self):
		prepare_slug(self)

	def validate(self):
		prepare_slug(self)
		route = frappe.db.get_single_value("Booking Settings", "public_route") or "book"
		# a rental has no public page of its own: its entry is the product page of the shop
		self.route = "" if self.booking_mode == "Rental" else f"{route}/{self.slug}"
		if self.is_new():
			for field, setting in INHERITED.items():
				if self.get(field) is None:
					self.set(field, frappe.db.get_single_value("Booking Settings", setting))
		with rule_errors():
			self.check_mode_unchanged()
			self.check_item_unique()
			if self.booking_mode == "Rental":
				self.check_rental_item()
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
			for row in self.resources:
				check_limits({name: row.get(name) for name in LIMITS}, lambda name, row=row: label(row, name))
				for field in ("buffer_before", "buffer_after"):
					check_minutes(label(row, field), row.get(field), cell=True)
			check_team(
				self.assignment,
				[
					(row.resource, frappe.db.get_value("Booking Resource", row.resource, "capacity"))
					for row in self.resources
				],
				published=bool(self.is_published),
			)


@frappe.whitelist()
def working_hours_in_effect(offer):
	"""For the Desk line "Working hours in effect": per unit of a rental service the schedule it uses and where that
	comes from (`unit`, `offer`, `group`, `default`, `none` = round the clock). Read only."""
	frappe.has_permission("Booking Offer", "read", offer, throw=True)
	from foss_booking.schedule.lookup import resolved

	event = frappe.get_doc("Booking Offer", offer)
	if event.booking_mode != "Rental":
		return []
	lines = []
	for row in event.resources:
		if not frappe.has_permission("Booking Resource", "read", row.resource):
			continue  # what the user may not read is not shown
		person = frappe.get_doc("Booking Resource", row.resource)
		schedule, source, group = resolved(person, event)
		if person.kind != "Resource":
			source = "person"  # a person's schedule is the one chosen on the person
		if schedule and not frappe.has_permission("Booking Availability Schedule", "read", schedule):
			schedule = None
		lines.append(
			{"unit": person.title or person.name, "schedule": schedule, "source": source, "group": group}
		)
	return lines
