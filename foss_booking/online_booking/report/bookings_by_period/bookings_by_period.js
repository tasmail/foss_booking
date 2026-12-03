frappe.query_reports["Bookings by Period"] = {
	filters: [
		{ fieldname: "from_date", label: __("From date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To date"), fieldtype: "Date" },
		{ fieldname: "group_by", label: __("Group by"), fieldtype: "Select", options: ["Day", "Week", "Month"], default: "Day" },
		{ fieldname: "specialist", label: __("Specialist"), fieldtype: "Link", options: "Booking Specialist" },
		{ fieldname: "event_type", label: __("Service"), fieldtype: "Link", options: "Booking Event Type" },
		{ fieldname: "source", label: __("Source"), fieldtype: "Select", options: ["", "Page", "Embed", "Staff"] },
	],
};
