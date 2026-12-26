frappe.ui.form.on("Booking Settings", {
	refresh(frm) {
		frm.set_query("rental_price_list", () => ({ filters: { selling: 1, enabled: 1 } }));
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
		if (frappe.user.has_role("Booking Manager") || frappe.user.has_role("System Manager")) {
			frm.add_custom_button(__("Preview slots"), () => preview_slots(frm));
		}
		if (frappe.model.can_write("Email Template")) {
			// the mail texts are standard Email Templates: written by who may write them (a System Manager)
			frm.add_custom_button(__("E-mail templates"), () =>
				frappe.set_route("List", "Email Template", { name: ["like", "Booking: %"] })
			);
		}
		if (frappe.user.has_role("Booking Manager") || frappe.user.has_role("System Manager")) {
			frm.add_custom_button(__("Create demo data"), () => create_demo(false), __("Demo data"));
			frm.add_custom_button(__("Remove demo data"), () => remove_demo(), __("Demo data"));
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
			{ fieldname: "offer", fieldtype: "Link", options: "Booking Offer", label: __("Service", null, "Booking"), reqd: 1 },
			{ fieldname: "resource", fieldtype: "Link", options: "Booking Resource", label: __("Resource") },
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
		const who = frappe.utils.escape_html(slot.resources.join(", "));
		return `<li>${frappe.utils.escape_html(slot.start)}${visitor} &middot; ${who}</li>`;
	});
	const body = lines.length ? `<ul>${lines.join("")}</ul>` : __("No free slots on this day.");
	const note = __("Times are in {0}", [frappe.utils.escape_html(result.zone)]);
	frappe.msgprint({ title: __("Preview slots"), message: `<p>${note}</p>${body}`, wide: true });
}

function create_demo(force) {
	// the server says in which language the demo would be made: the language of the user who clicks
	frappe.call({
		method: "foss_booking.demo.demo_status",
		type: "GET",
		callback: (response) => confirm_demo(force, (response.message || {}).language_name),
	});
}

function confirm_demo(force, language) {
	const ask = force
		? __(
				"This site already has real bookings. Creating the demo data on a live site publishes three bookable services until you remove it. When Webshop is installed, it also publishes three rental services and three shop products with pictures and prices. The name, look, language and contacts of the site are not changed, and the real bookings stay as they are. Create it anyway?"
		  )
		: __("Create a small demo business with services, resources and sample bookings? It sends no mail.");
	const where = language
		? " " + __("The demo will be created in this language, the language of your user: {0}.", [language])
		: "";
	frappe.confirm(ask + where, () => {
		frappe.call({
			method: "foss_booking.demo.create_demo_data",
			args: { force: force ? 1 : 0 },
			freeze: true,
			callback: (response) => {
				const result = response.message || {};
				if (result.status === "refused" && result.reason === "bookings") {
					create_demo(true);
				} else if (result.status === "queued" || result.status === "running") {
					// a background job makes it: its progress bar shows, then its answer (`demo_answer`)
					frappe.realtime.off("foss_booking_demo", demo_answer);
					frappe.realtime.on("foss_booking_demo", demo_answer);
					frappe.show_alert({
						message: __("The demo data is being created. Its progress is shown here."),
						indicator: "blue",
					});
				} else {
					demo_answer(result);
				}
			},
		});
	});
}

function demo_answer(result) {
	frappe.realtime.off("foss_booking_demo", demo_answer);
	frappe.hide_progress(); // a failed or refused job leaves its progress bar open
	if (["refused", "failed", "running"].includes(result.status)) {
		frappe.msgprint(result.message);
	} else if (result.status === "exists") {
		frappe.msgprint(__("The demo data already exists."));
	} else if (result.message) {
		frappe.msgprint(result.message);
	} else {
		frappe.show_alert({ message: __("Demo data created."), indicator: "green" });
	}
}

function remove_demo() {
	frappe.confirm(
		__("Delete all demo data? The demo bookings, services, resources and rental products are removed. It is refused while a real booking or order uses them."),
		() => {
			frappe.call({
				method: "foss_booking.demo.remove_demo_data",
				freeze: true,
				callback: (response) => {
					const result = response.message || {};
					if (result.status === "refused") {
						frappe.msgprint(result.message);
					} else {
						frappe.show_alert({ message: __("Demo data removed."), indicator: "green" });
					}
				},
			});
		}
	);
}
