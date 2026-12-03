app_name = "foss_booking"
app_title = "Online Booking"
app_publisher = "FOSS-On-Line"
app_description = (
	"Online booking for Frappe and ERPNext: services, specialists, a public booking page, reminders"
)
app_email = "foss@foss.ua"
app_license = "mit"

required_apps = ["frappe"]

after_install = ["foss_booking.install.after_install"]
after_migrate = ["foss_booking.install.ensure_roles"]
