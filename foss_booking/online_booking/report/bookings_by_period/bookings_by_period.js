frappe.query_reports["Bookings by Period"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date" },
		{ fieldname: "group_by", label: __("Group by"), fieldtype: "Select", options: ["Day", "Week", "Month"], default: "Day" },
		{ fieldname: "resource", label: __("Resource"), fieldtype: "Link", options: "Booking Resource" },
		{ fieldname: "offer", label: __("Service", null, "Booking"), fieldtype: "Link", options: "Booking Offer" },
		{ fieldname: "source", label: __("Source"), fieldtype: "Select", options: ["", "Page", "Embed", "Staff"] },
	],
};
