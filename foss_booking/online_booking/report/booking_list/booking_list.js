frappe.query_reports["Booking List"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date" },
		{ fieldname: "specialist", label: __("Specialist"), fieldtype: "Link", options: "Booking Specialist" },
		{ fieldname: "event_type", label: __("Service"), fieldtype: "Link", options: "Booking Event Type" },
		{ fieldname: "status", label: __("Status"), fieldtype: "Select", options: ["", "Pending confirmation", "Pending payment", "Confirmed", "Needs attention", "Cancelled", "Completed", "No-show", "Expired"] },
		{ fieldname: "source", label: __("Source"), fieldtype: "Select", options: ["", "Page", "Embed", "Staff"] },
	],
};
