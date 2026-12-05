import frappe
from frappe.model.document import Document

from foss_booking.rules import (
	ADDED_ROUTES,
	LIMITS,
	MSG_NEEDS_ZONE,
	MSG_ROUTE_RESERVED,
	MSG_ROUTE_SHADOWS,
	RuleError,
	check_brand_colour,
	check_default_language,
	check_email_texts,
	check_languages,
	check_limits,
	check_logo,
	check_minutes,
	check_origin,
	check_reminders,
	check_route,
	check_url,
	check_zone,
)
from foss_booking.shadow import site_resolves
from foss_booking.utils import label, rule_errors

NOT_NEGATIVE = (  # the rest of the counts; the ones in LIMITS have their own ceilings
	"hold_minutes_unpaid",
	"email_confirmation_hold_minutes",
	"max_bookings_per_email_per_day",
	"max_open_bookings_per_email",
	"rental_open_requests_per_product",
	"retention_months",
	"mail_body_retention_days",
	"max_mails_per_recipient_per_day",
	"data_mail_limit_per_day",
)


class BookingSettings(Document):
	def check_public_route(self):
		"""A changed address must be free: not reserved and not a page of the site. An address that is already in use
		only warns (an existing install must keep saving): the booking pages win over the site's page."""
		changed = self.is_new() or self.has_value_changed("public_route")
		try:
			check_route(self.public_route)
		except RuleError as error:
			if changed or self.public_route not in ADDED_ROUTES:
				raise
			warn(error.template, **error.params)
		if site_resolves(self.public_route):
			if changed:
				raise RuleError(MSG_ROUTE_RESERVED, route=self.public_route)
			warn(MSG_ROUTE_SHADOWS, route=self.public_route)

	def on_update(self):
		"""The menu entry (a Top Bar Item of Website Settings) follows `enabled` and `public_route`; pages of the website
		are cached: drop them when the link changes. `bench` or `db_set` edits do not run this; clear the website cache
		by hand after them (the next migrate puts the menu entry right)."""
		if self.has_value_changed("enabled") or self.has_value_changed("public_route"):
			from foss_booking.install import sync_menu_entry

			before = self.get_doc_before_save()
			sync_menu_entry(
				self.enabled,
				(self.public_route or "book").strip("/"),
				(before.public_route or "").strip("/") if before else None,
			)
		if any(self.has_value_changed(name) for name in ("enabled", "public_route", "allow_indexing")):
			from frappe.website.utils import clear_website_cache

			clear_website_cache()

	def validate(self):
		with rule_errors():
			if self.business_time_zone:
				check_zone(self.business_time_zone)
			elif self.enabled:
				raise RuleError(MSG_NEEDS_ZONE)
			offered = [row.language for row in self.languages_offered]
			check_languages(offered)
			check_default_language(self.default_language, offered)
			check_minutes(label(self, "slot_step_minutes"), self.slot_step_minutes, positive=True, cell=True)
			for name in ("buffer_before", "buffer_after"):
				check_minutes(label(self, name), self.get(name), cell=True)
			check_limits({name: self.get(name) for name in LIMITS}, lambda name: label(self, name))
			for name in NOT_NEGATIVE:
				check_minutes(label(self, name), self.get(name))
			check_reminders([row.minutes_before for row in self.reminder_offsets])
			check_email_texts([(row.kind, row.language, row.subject, row.body) for row in self.email_texts])
			self.check_public_route()
			check_brand_colour(self.brand_colour)
			check_logo(
				self.logo, self.logo and frappe.db.get_value("File", {"file_url": self.logo}, "file_size")
			)
			check_url(self.terms_url)
			check_url(self.privacy_url)
			for row in self.embed_allowed_origins:
				check_origin(row.origin)


def warn(template, **params):
	"""A message in the Desk that does not stop the save."""
	frappe.msgprint(frappe._(template).format(**params), indicator="orange", alert=True)
