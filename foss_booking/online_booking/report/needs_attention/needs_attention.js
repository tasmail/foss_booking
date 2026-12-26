frappe.query_reports["Needs Attention"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date" },
		{ fieldname: "resource", label: __("Resource"), fieldtype: "Link", options: "Booking Resource" },
		{ fieldname: "offer", label: __("Service", null, "Booking"), fieldtype: "Link", options: "Booking Offer" },
	],
};
