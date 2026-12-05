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
			frm.add_custom_button(__("Preview e-mail"), () => preview_email(frm));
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

const MAIL_KINDS = [
	"confirmation",
	"reminder",
	"cancelled",
	"rescheduled",
	"owner_new",
	"owner_cancelled",
	"owner_update",
	"confirm_link",
	"manage_link",
	"export_link",
	"erase_link",
	"owner_attention",
	"rental_received",
	"rental_declined",
	"owner_rental_new",
	"rental_expired",
];

// Shows the designed mail of a sample booking in a sandboxed frame (no script runs in it). The form values that are
// not saved yet are used; nothing is written and nothing is sent.
function preview_email(frm) {
	const dialog = new frappe.ui.Dialog({
		title: __("Preview e-mail"),
		size: "large",
		fields: [
			{ fieldname: "kind", fieldtype: "Select", label: __("E-mail kind"), options: MAIL_KINDS.join("\n"), default: "confirmation", change: refresh },
			{ fieldname: "language", fieldtype: "Select", label: __("Language"), options: "uk\nru\nen", default: frm.doc.default_language || "en", change: refresh },
			{ fieldname: "frame", fieldtype: "HTML" },
		],
	});
	function refresh() {
		const values = dialog.get_values(true) || {};
		frappe.call({
			method: "foss_booking.online_booking.preview.preview_email",
			args: {
				kind: values.kind,
				language: values.language,
				brand_colour: frm.doc.brand_colour || "",
				logo: frm.doc.logo || "",
				footers: { uk: frm.doc.footer_text_uk, ru: frm.doc.footer_text_ru, en: frm.doc.footer_text_en },
			},
			callback: (response) => {
				const frame = document.createElement("iframe");
				frame.setAttribute("sandbox", "");
				frame.setAttribute("title", __("Preview e-mail"));
				frame.style.cssText = "width:100%;height:60vh;border:1px solid #d1d8dd;border-radius:6px;";
				frame.srcdoc = response.message.html;
				const holder = dialog.get_field("frame").$wrapper;
				holder.empty();
				holder.append(frame);
			},
		});
	}
	dialog.show();
	refresh();
}

function create_demo(force) {
	const ask = force
		? __(
				"This site already has real bookings. Creating the demo data on a live site overwrites the public settings (business name, brand colour, consent text, footer, contact e-mail, default language) and publishes three bookable services until you remove it. When ERPNext and Webshop are installed, it also publishes three rental services and three shop products with prices. The real bookings stay as they are. Create it anyway?"
		  )
		: __("Create a small demo business with services, specialists and sample bookings? It sends no mail.");
	frappe.confirm(ask, () => {
		frappe.call({
			method: "foss_booking.demo.create_demo_data",
			args: { force: force ? 1 : 0 },
			freeze: true,
			callback: (response) => {
				const result = response.message || {};
				if (result.status === "refused" && result.reason === "bookings") {
					create_demo(true);
				} else if (result.status === "refused") {
					frappe.msgprint(result.message);
				} else if (result.status === "exists") {
					frappe.msgprint(__("The demo data already exists."));
				} else {
					frappe.show_alert({
						message: result.rentals_skipped
							? __("Demo data created. The rental products were skipped: they need ERPNext and Webshop.")
							: __("Demo data created."),
						indicator: "green",
					});
				}
			},
		});
	});
}

function remove_demo() {
	frappe.confirm(
		__("Delete all demo data? The demo bookings, services, specialists and rental products are removed and the settings are put back. It is refused while a real booking or order uses them."),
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
