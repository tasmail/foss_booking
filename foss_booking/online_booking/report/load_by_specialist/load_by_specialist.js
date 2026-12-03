frappe.query_reports["Load by Specialist"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date" },
		{ fieldname: "specialist", label: __("Specialist"), fieldtype: "Link", options: "Booking Specialist" },
	],
};
