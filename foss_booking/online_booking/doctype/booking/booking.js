frappe.ui.form.on("Booking", {
	refresh(frm) {
		if (frm.is_new()) {
			return;
		}
		const call = (method) =>
			frappe.call({
				method: `foss_booking.booking_core.actions.${method}`,
				args: { name: frm.doc.name },
				freeze: true,
				callback: () => frm.reload_doc(),
			});
		if (frm.doc.billed_hours) {
			frm.set_df_property("resource", "label", __("Machine")); // a rental: the resource is a machine
		}
		const manager = frappe.user.has_role("Booking Manager") || frappe.user.has_role("System Manager");
		if (manager && frm.doc.status === "Pending confirmation" && frm.doc.owner_pending_since && frm.doc.hold_expires_at) {
			frm.dashboard.add_comment(
				__("Waiting for your decision until {0}", [frappe.datetime.str_to_user(frm.doc.hold_expires_at)]),
				"orange",
				true
			);
		}
		const open = ["Pending confirmation", "Pending payment", "Confirmed", "Needs attention"];
		if (manager && frm.doc.status === "Pending confirmation" && frm.doc.source !== "Order line" && (!frm.doc.hold_expires_at || frm.doc.owner_pending_since)) {
			frm.add_custom_button(__("Approve"), () => call("approve"), __("Actions"));
		}
		if (["Confirmed", "Needs attention"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Mark as completed"), () => call("mark_completed"), __("Actions"));
			frm.add_custom_button(__("Mark as no-show"), () => call("mark_no_show"), __("Actions"));
		}
		if (open.includes(frm.doc.status)) {
			frm.add_custom_button(
				__("Reschedule booking"),
				() =>
					frappe.prompt(
						[
							{
								fieldname: "start",
								fieldtype: "Data",
								label: __("Start (business time zone, YYYY-MM-DD HH:MM)"),
								reqd: 1,
							},
						],
						(values) =>
							frappe.call({
								method: "foss_booking.booking_core.actions.reschedule",
								args: { name: frm.doc.name, start: values.start },
								freeze: true,
								callback: () => frm.reload_doc(),
							}),
						__("Reschedule booking")
					),
				__("Actions")
			);
			frm.add_custom_button(__("Cancel booking"), () => call("cancel"), __("Actions"));
		}
	},
});
