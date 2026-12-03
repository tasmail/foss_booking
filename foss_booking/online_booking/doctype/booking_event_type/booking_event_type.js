// A new service starts with the default rules of Booking Settings (the server fills any left empty).
const INHERITED = [
	"slot_step_minutes",
	"buffer_before",
	"buffer_after",
	"min_notice_minutes",
	"horizon_days",
	"daily_limit",
	"cancel_cutoff_hours",
	"reschedule_cutoff_hours",
];

frappe.ui.form.on("Booking Event Type", {
	onload(frm) {
		if (!frm.is_new()) {
			return;
		}
		frappe.call({
			method: "frappe.client.get",
			args: { doctype: "Booking Settings", name: "Booking Settings" },
			callback: (response) => {
				const settings = response.message || {};
				INHERITED.forEach((field) => {
					if (!frm.doc[field] && settings[field]) {
						frm.set_value(field, settings[field]);
					}
				});
			},
		});
	},
});
