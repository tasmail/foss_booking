frappe.ui.form.on("Booking Settings", {
	refresh(frm) {
		set_zone_options(frm);
		if (!frm.doc.enabled) {
			frm.set_intro(
				__("The public booking pages are closed while Public booking is off."),
				"orange"
			);
		}
		if (!frm.doc.business_time_zone) {
			frm.dashboard.add_comment(__("Choose the business time zone."), "red", true);
		}
		if (frappe.user.has_role("Booking Manager")) {
			frm.add_custom_button(__("Preview slots"), () => preview_slots(frm));
		}
	},
});

function set_zone_options(frm) {
	try {
		const zones = Intl.supportedValuesOf("timeZone").join("\n");
		frm.set_df_property("business_time_zone", "options", zones);
	} catch (error) {
		// An old browser: the field stays a free text and the server checks the name.
	}
}

function preview_slots(frm) {
	frappe.prompt(
		[
			{ fieldname: "event_type", fieldtype: "Link", options: "Booking Event Type", label: __("Service"), reqd: 1 },
			{ fieldname: "specialist", fieldtype: "Link", options: "Booking Specialist", label: __("Specialist") },
			{
				fieldname: "date",
				fieldtype: "Date",
				label: __("Date"),
				reqd: 1,
				default: frappe.datetime.add_days(frappe.datetime.get_today(), 1),
			},
			{ fieldname: "visitor_zone", fieldtype: "Data", label: __("Visitor time zone") },
		],
		(values) => {
			frappe.call({
				method: "foss_booking.online_booking.preview.preview_slots",
				args: values,
				callback: (response) => show_slots(response.message),
			});
		},
		__("Preview slots"),
		__("Show")
	);
}

function show_slots(result) {
	const lines = result.slots.map((slot) => {
		const visitor = slot.start_visitor ? ` (${frappe.utils.escape_html(slot.start_visitor)})` : "";
		const who = frappe.utils.escape_html(slot.specialists.join(", "));
		return `<li>${frappe.utils.escape_html(slot.start)}${visitor} &middot; ${who}</li>`;
	});
	const body = lines.length ? `<ul>${lines.join("")}</ul>` : __("No free slots on this day.");
	const note = __("Times are in {0}", [frappe.utils.escape_html(result.zone)]);
	frappe.msgprint({ title: __("Preview slots"), message: `<p>${note}</p>${body}`, wide: true });
}
