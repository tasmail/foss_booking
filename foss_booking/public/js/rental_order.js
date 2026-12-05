// Rental and booking lines on Quotation and Sales Order (foss_booking/orders.py does the work on save): a line whose
// Item has a Booking Offer is marked, so the "Rental period" fields show, and its unit is chosen among the Offer's.
// Loaded for both doctypes (hooks.py doctype_js); the handlers are registered once.
if (!window.foss_booking_rental_order) {
	window.foss_booking_rental_order = true;
	let units = null; // {item_code: [Booking Resource]}, read once per page
	const load = () =>
		units
			? Promise.resolve(units)
			: frappe.xcall("foss_booking.orders.rental_items").then((map) => (units = map || {}));

	for (const doctype of ["Quotation", "Sales Order"]) {
		frappe.ui.form.on(doctype, {
			setup(frm) {
				frm.set_query("booking_resource", "items", (doc, cdt, cdn) => ({
					filters: { name: ["in", (units && units[locals[cdt][cdn].item_code]) || []] },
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
