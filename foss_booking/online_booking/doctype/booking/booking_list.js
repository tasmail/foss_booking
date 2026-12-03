frappe.listview_settings["Booking"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = {
			"Pending confirmation": "orange",
			"Pending payment": "orange",
			Confirmed: "green",
			"Needs attention": "red",
			Cancelled: "gray",
			Completed: "blue",
			"No-show": "red",
			Expired: "gray",
		};
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
