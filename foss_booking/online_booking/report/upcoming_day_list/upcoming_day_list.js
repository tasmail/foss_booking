frappe.query_reports["Upcoming Day List"] = {
	filters: [
		{ fieldname: "date", label: __("Date"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "specialist", label: __("Specialist"), fieldtype: "Link", options: "Booking Specialist" },
	],
};
