// Rental and booking lines on Quotation and Sales Order (foss_booking/orders.py does the work on save): a line whose
// Item has a Booking Offer is marked, so the "Rental period" fields show, and its unit is chosen among the Offer's
// (`orders.offer_units`, also for a seller who cannot read Booking Resource). Loaded for both doctypes (hooks.py
// doctype_js); the handlers are registered once.
if (!window.foss_booking_rental_order) {
	window.foss_booking_rental_order = true;
	let pending = null; // the {item_code: [Booking Resource]} map, asked for once per page
	const load = () =>
		pending ||
		(pending = frappe
			.xcall("foss_booking.orders.rental_items")
			.then((map) => map || {})
			.catch(() => {
				pending = null; // a failed call is asked again by the next line
				return {};
			}));

	for (const doctype of ["Quotation", "Sales Order"]) {
		frappe.ui.form.on(doctype, {
			setup(frm) {
				frm.set_query("booking_resource", "items", (doc, cdt, cdn) => ({
					query: "foss_booking.orders.offer_units",
					filters: { item_code: locals[cdt][cdn].item_code || "", doctype },
				}));
			},
			onload() {
				load();
			},
		});
		frappe.ui.form.on(`${doctype} Item`, {
			item_code(frm, cdt, cdn) {
				load().then((map) => {
					const row = locals[cdt][cdn];
					const rental = row.item_code && map[row.item_code] ? 1 : 0;
					if ((row.is_bookable || 0) !== rental) {
						frappe.model.set_value(cdt, cdn, "is_bookable", rental).then(() => frm.refresh_fields());
					}
				});
			},
		});
	}
}
