frappe.query_reports["Load by Resource"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date", default: frappe.datetime.add_days(frappe.datetime.get_today(), -13) },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "resource", label: __("Resource"), fieldtype: "Link", options: "Booking Resource" },
	],
};
