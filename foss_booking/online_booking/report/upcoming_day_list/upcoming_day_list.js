frappe.query_reports["Upcoming Day List"] = {
	filters: [
		{ fieldname: "date", label: __("Date"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "resource", label: __("Resource"), fieldtype: "Link", options: "Booking Resource" },
	],
};
