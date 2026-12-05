// The "Rental" tab of an Item (custom fields of `foss_booking/item_rental.py`): the link to the Item's booking offer,
// or the "Make rentable" button. The Item's requests and bookings are in the Connections ("Online booking").
function show_booking_offer(frm) {
	const field = frm.get_field("booking_offer_html");
	if (!field) {
		return;
	}
	const $box = field.$wrapper.empty();
	if (frm.is_new()) {
		$box.append($("<p class='text-muted'>").text(__("Save the item first.")));
		return;
	}
	frappe.call({
		method: "foss_booking.item_rental.offer_of_item",
		args: { item: frm.doc.name },
		callback: (r) => {
			const info = r.message || {};
			$box.empty();
			if (info.offer) {
				const $line = $("<p>").text(__("Booking offer") + ": ");
				$("<a>")
					.attr("href", frappe.utils.get_form_link("Booking Offer", info.offer.name))
					.text(info.offer.title || info.offer.name)
					.appendTo($line);
				$box.append($line);
			} else if (info.used) {
				$box.append($("<p class='text-muted'>").text(__("This item already has a booking offer.")));
			} else if (info.can_make) {
				$box.append(
					$("<p class='text-muted'>").text(
						__("Makes a rental offer for this item: one machine named after the item, a minimum of 1 hour, the default working hours (around the clock when there are none). A stock item becomes a non-stock item counted in hours.")
					)
				);
				$("<button class='btn btn-default btn-sm'>")
					.text(__("Make rentable"))
					.on("click", () => make_rentable(frm))
					.appendTo($box);
			} else {
				$box.append($("<p class='text-muted'>").text(__("This item is not rented out.")));
			}
		},
	});
}

function make_rentable(frm) {
	frappe.call({
		method: "foss_booking.item_rental.make_rentable",
		args: { item: frm.doc.name },
		freeze: true,
		callback: (r) => {
			if (r.message) {
				frappe.show_alert({ message: __("The booking offer {0} was made.", [r.message]), indicator: "green" });
				frm.reload_doc();
			}
		},
	});
}

frappe.ui.form.on("Item", {
	refresh(frm) {
		show_booking_offer(frm);
	},
});
