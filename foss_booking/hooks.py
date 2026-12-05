app_name = "foss_booking"
app_title = "Online Booking"
app_publisher = "FOSS-On-Line"
app_description = (
	"Online booking for Frappe and ERPNext: services, resources, a public booking page, reminders"
)
app_email = "foss@foss.ua"
app_license = "mit"

required_apps = ["frappe", "erpnext"]

# The kit (`website_kit`) reads this to put "Online booking" in its menu; see `integration.py`.
website_kit_partners = "foss_booking.integration.kit_contribution"

after_install = ["foss_booking.install.after_install", "foss_booking.item_rental.ensure_setup"]
before_uninstall = "foss_booking.install.before_uninstall"
after_migrate = ["foss_booking.install.after_migrate", "foss_booking.item_rental.ensure_setup"]

permission_query_conditions = {
	"Booking": "foss_booking.permissions.booking_query_conditions",
	"Booking Resource": "foss_booking.permissions.resource_query_conditions",
	"Booking Availability Schedule": "foss_booking.permissions.schedule_query_conditions",
}
has_permission = {
	"Booking": "foss_booking.permissions.has_booking_permission",
	"Booking Resource": "foss_booking.permissions.has_resource_permission",
	"Booking Availability Schedule": "foss_booking.permissions.has_schedule_permission",
}

# The public pages answer every path under the public route of Booking Settings (`pages/render.py`); the JSON
# endpoints get their headers here. A CAPTCHA (for example `frappe_guard`) can refuse a booking form: list a function
# `check(form: dict, client_address: str) -> bool` in `foss_booking_form_checks` of the hooks of its app; False refuses.
page_renderer = ["foss_booking.pages.render.BookingPageRenderer"]
after_request = ["foss_booking.pages.api.add_headers"]
doc_events = {
	"Booking": {
		"on_update": "foss_booking.pages.service.booking_changed",
		"on_trash": "foss_booking.pages.service.booking_changed",
	},
	# the Webshop page of a rental product holds our marker and is cached (`webshop.py`)
	"Booking Offer": {
		"on_update": "foss_booking.webshop.clear_product_pages",
		"on_trash": "foss_booking.webshop.clear_product_pages",
	},
}
update_website_context = ["foss_booking.webshop.mark_rental_item"]

# The bookings in the Connections of these forms (group "Online booking", `visibility.py`) and the "Rental" tab of an
# Item (`item_rental.py`, custom fields made by `after_migrate`)
override_doctype_dashboards = {
	"Item": "foss_booking.visibility.item_dashboard",
	"Employee": "foss_booking.visibility.employee_dashboard",
	"Customer": "foss_booking.visibility.customer_dashboard",
	"Booking Resource": "foss_booking.visibility.resource_dashboard",
	"Booking Offer": "foss_booking.visibility.offer_dashboard",
}
doctype_js = {"Item": "public/js/item.js"}

scheduler_events = {
	"cron": {
		"*/5 * * * *": [
			"foss_booking.booking_core.jobs.expire_holds",
			"foss_booking.calendars.jobs.refresh_calendars",
			"foss_booking.privacy.jobs.process_data_requests",
		],
		"*/10 * * * *": ["foss_booking.notify.reminders.send_reminders"],
	},
	"daily": [
		"foss_booking.shadow.warn_if_shadowed",
		"foss_booking.notify.purge.purge_mail_bodies",
		"foss_booking.privacy.jobs.purge_old_data",
		"foss_booking.booking_core.tzrecheck.recheck_future_bookings",
	],
}

# `{{ foss_booking_webhook(doc) }}` in the request structure of a Frappe Webhook on Booking (booking_core/payload.py);
# `foss_booking_slip` and `foss_booking_day_list` give the safe values of the print formats of a booking
jinja = {
	"methods": [
		"foss_booking.booking_core.service.foss_booking_webhook",
		"foss_booking.reports.printing.foss_booking_slip",
		"foss_booking.reports.printing.foss_booking_day_list",
	]
}
