frappe.ui.form.on("Booking Calendar Connection", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.provider !== "ICS feed") {
			return;
		}
		frm.add_custom_button(__("Test connection"), () => {
			frappe.call({
				method: "foss_booking.calendars.actions.test_connection",
				args: { name: frm.doc.name },
				freeze: true,
				callback(r) {
					const out = r.message || {};
					frappe.msgprint({
						title: __("Test connection"),
						message: out.message,
						indicator: out.ok ? "green" : "red",
					});
				},
			});
		});
	},
});
