app_name = "foss_booking"
app_title = "Online Booking"
app_publisher = "Andrii Tkachenko"
app_description = (
	"Online booking for Frappe and ERPNext: services, resources, a public booking page, reminders"
)
app_email = "foss@foss.ua"
app_license = "AGPL-3.0-or-later"

required_apps = ["frappe", "erpnext"]

# The kit (`website_kit`) reads this to put "Online booking" in its menu; see `integration.py`.
website_kit_partners = "foss_booking.integration.kit_contribution"

after_install = [
	"foss_booking.install.after_install",
	"foss_booking.item_rental.ensure_setup",
	"foss_booking.install.check_cart_templates",
]
before_uninstall = "foss_booking.install.before_uninstall"
after_migrate = [
	"foss_booking.install.after_migrate",
	"foss_booking.item_rental.ensure_setup",
	"foss_booking.install.check_cart_templates",
]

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
		# `shop.booking_changed`: a customer who cancels a waiting shop request from the manage link cancels the request
		"on_update": ["foss_booking.pages.service.booking_changed", "foss_booking.shop.booking_changed"],
		"on_trash": "foss_booking.pages.service.booking_changed",
	},
	# the Webshop page of a rental product holds the period picker and is cached (`shop.py`); `orders.py` caches which
	# Item has an Offer
	"Booking Offer": {
		"on_update": ["foss_booking.shop.clear_product_pages", "foss_booking.orders.clear_item_offers"],
		"on_trash": ["foss_booking.shop.clear_product_pages", "foss_booking.orders.clear_item_offers"],
	},
	# Webshop's price block shows the oldest edited Item Price of the list: the hourly row of a rental Item stays it
	"Item Price": {"on_update": "foss_booking.rental.rates.hourly_first"},
	# rental and booking lines of a Desk Quotation or Sales Order hold their period (`orders.py`); the Webshop cart and
	# the rental request it becomes are the Quotations of `shop.py` (`order_type` "Shopping Cart", which `orders.py`
	# leaves alone); the Sales Order of an approved request is `orders.py`'s, plus the two checks of `shop.py`
	"Quotation": {
		"before_validate": ["foss_booking.orders.before_validate", "foss_booking.shop.before_validate"],
		"before_save": ["foss_booking.orders.hold_lines", "foss_booking.shop.before_save"],
		"before_submit": "foss_booking.orders.hold_lines",
		"on_submit": ["foss_booking.orders.on_submit", "foss_booking.shop.on_submit"],
		"on_cancel": ["foss_booking.orders.release_all", "foss_booking.shop.release"],
		"on_trash": ["foss_booking.orders.release_all", "foss_booking.shop.release"],
		"on_update_after_submit": [
			"foss_booking.orders.after_submit_change",
			"foss_booking.shop.after_submit_change",
		],
	},
	"Sales Order": {
		"before_validate": ["foss_booking.orders.before_validate", "foss_booking.shop.check_request_alive"],
		"before_save": "foss_booking.orders.hold_lines",
		"before_submit": "foss_booking.orders.hold_lines",
		"on_submit": ["foss_booking.orders.on_submit", "foss_booking.shop.approved"],
		"on_cancel": "foss_booking.orders.release_all",
		"on_trash": "foss_booking.orders.release_all",
		"on_update_after_submit": "foss_booking.orders.after_submit_change",
	},
	# the customer who pays an order on the portal is the payer of the gateway, not the staff user who made the order
	"Payment Request": {"before_insert": "foss_booking.payment.payer_email"},
}
update_website_context = ["foss_booking.shop.product_page", "foss_booking.shop.order_page"]

# Webshop's checkout must not order a rental cart directly (it would confirm the period with no owner approval): both
# targets are guards in `shop.py`, themselves `@frappe.whitelist()`, that call the original for every other cart
override_whitelisted_methods = {
	"webshop.webshop.shopping_cart.cart.place_order": "foss_booking.shop.place_order",
	"webshop.webshop.shopping_cart.cart.request_for_quotation": "foss_booking.shop.request_for_quotation",
}

# The bookings in the Connections of these forms (group "Online booking", `visibility.py`) and the "Rental" tab of an
# Item (`item_rental.py`, custom fields made by `after_migrate`)
override_doctype_dashboards = {
	"Item": "foss_booking.visibility.item_dashboard",
	"Employee": "foss_booking.visibility.employee_dashboard",
	"Customer": "foss_booking.visibility.customer_dashboard",
	"Booking Resource": "foss_booking.visibility.resource_dashboard",
	"Booking Offer": "foss_booking.visibility.offer_dashboard",
}
# Desk: the description of a Datetime field is translated before Frappe adds the time zone to it
app_include_js = ["/assets/foss_booking/js/datetime_description.js"]
doctype_js = {
	"Item": "public/js/item.js",
	"Quotation": "public/js/rental_order.js",
	"Sales Order": "public/js/rental_order.js",
}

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
# `foss_booking_slip` and `foss_booking_day_list` give the safe values of the print formats of a booking; the
# `foss_booking_cart_*` ones serve the Webshop cart templates of `templates/includes/cart/`
jinja = {
	"methods": [
		"foss_booking.booking_core.service.foss_booking_webhook",
		"foss_booking.reports.printing.foss_booking_slip",
		"foss_booking.reports.printing.foss_booking_day_list",
		"foss_booking.shop.foss_booking_cart_line",
		"foss_booking.shop.foss_booking_cart_has_rental",
	]
}
