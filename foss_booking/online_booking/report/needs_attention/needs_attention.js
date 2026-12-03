frappe.query_reports["Needs Attention"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date" },
		{ fieldname: "specialist", label: __("Specialist"), fieldtype: "Link", options: "Booking Specialist" },
		{ fieldname: "event_type", label: __("Service"), fieldtype: "Link", options: "Booking Event Type" },
	],
};
