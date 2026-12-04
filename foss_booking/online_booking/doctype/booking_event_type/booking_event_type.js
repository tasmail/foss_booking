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

const SOURCES = {
	unit: (group) => __("chosen on the machine"),
	person: (group) => __("chosen on the person"),
	product: (group) => __("this product"),
	group: (group) => __("item group {0}", [group]),
	default: (group) => __("default for all products"),
	none: (group) => __("around the clock"),
};

function show_working_hours(frm) {
	if (frm.is_new() || frm.doc.booking_mode !== "Rental") {
		return;
	}
	frappe.call({
		method: "foss_booking.online_booking.doctype.booking_event_type.booking_event_type.working_hours_in_effect",
		args: { event_type: frm.doc.name },
		callback: (response) => {
			const lines = (response.message || []).map(
				(row) => `${frappe.utils.escape_html(row.unit)}: ${frappe.utils.escape_html(row.schedule || __("no schedule"))} (${frappe.utils.escape_html(SOURCES[row.source](row.group))})`
			);
			if (lines.length) {
				frm.dashboard.set_headline(__("Working hours in effect") + ": " + lines.join("; "));
			}
		},
	});
}

frappe.ui.form.on("Booking Event Type", {
	refresh(frm) {
		show_working_hours(frm);
	},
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
