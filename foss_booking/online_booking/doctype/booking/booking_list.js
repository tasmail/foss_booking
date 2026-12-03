frappe.listview_settings["Booking"] = {
	add_fields: ["status"],
	onload(listview) {
		if (!frappe.user.has_role("Booking Manager") && !frappe.user.has_role("System Manager")) {
			return;
		}
		listview.page.add_inner_button(__("New booking"), () => {
			const dialog = new frappe.ui.Dialog({
				title: __("New booking"),
				fields: [
					{ fieldname: "event_type", fieldtype: "Link", options: "Booking Event Type", label: __("Service"), reqd: 1 },
					{ fieldname: "specialist", fieldtype: "Link", options: "Booking Specialist", label: __("Specialist") },
					{ fieldname: "start", fieldtype: "Data", label: __("Start (business time zone, YYYY-MM-DD HH:MM)"), reqd: 1 },
					{ fieldname: "booker_name", fieldtype: "Data", label: __("Customer name"), reqd: 1 },
					{ fieldname: "booker_email", fieldtype: "Data", options: "Email", label: __("Customer e-mail"), reqd: 1 },
					{ fieldname: "booker_phone", fieldtype: "Data", options: "Phone", label: __("Customer phone") },
					{ fieldname: "notes", fieldtype: "Small Text", label: __("Booker note") },
					{ fieldname: "override", fieldtype: "Check", label: __("Ignore minimum notice and working hours") },
				],
				primary_action_label: __("Create booking"),
				primary_action(values) {
					frappe.call({
						method: "foss_booking.booking_core.actions.new_booking",
						args: values,
						freeze: true,
						callback(r) {
							if (r.message) {
								dialog.hide();
								frappe.set_route("Form", "Booking", r.message.name);
							}
						},
					});
				},
			});
			dialog.show();
		});
	},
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
