frappe.query_reports["Booking List"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date" },
		{ fieldname: "resource", label: __("Resource"), fieldtype: "Link", options: "Booking Resource" },
		{ fieldname: "offer", label: __("Service", null, "Booking"), fieldtype: "Link", options: "Booking Offer" },
		{ fieldname: "status", label: __("Status"), fieldtype: "Select", options: ["", "Pending confirmation", "Pending payment", "Confirmed", "Needs attention", "Cancelled", "Completed", "No-show", "Expired"] },
		{ fieldname: "source", label: __("Source"), fieldtype: "Select", options: ["", "Page", "Embed", "Staff"] },
	],
};
