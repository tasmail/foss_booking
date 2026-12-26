// Frappe 16 lays the phone cards out as a table, so one long row pushes the status of every card off the screen
frappe.dom.set_style(
	`@media (max-width: 576px) {
		.frappe-list .result-container .result:has(.mobile-layout-line):has(.list-row-checkbox[data-doctype="Booking"]) {
			display: block;
		}
	}`,
	"foss-booking-list"
);

frappe.listview_settings["Booking"] = {
	add_fields: ["status"],
	onload(listview) {
		// Frappe 16 gives every list column the same width, which cuts the customer name short
		if (listview.column_max_widths && !frappe.is_mobile()) {
			const name = listview.columns.find((column) => column.df && column.df.fieldname === "booker_name");
			if (name && !name.df.width) {
				listview.column_max_widths.booker_name = 200;
			}
		}
		if (!frappe.user.has_role("Booking Manager") && !frappe.user.has_role("System Manager")) {
			return;
		}
		listview.page.add_inner_button(__("New booking"), () => {
			const dialog = new frappe.ui.Dialog({
				title: __("New booking"),
				fields: [
					{ fieldname: "offer", fieldtype: "Link", options: "Booking Offer", label: __("Service", null, "Booking"), reqd: 1 },
					{ fieldname: "resource", fieldtype: "Link", options: "Booking Resource", label: __("Resource") },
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
