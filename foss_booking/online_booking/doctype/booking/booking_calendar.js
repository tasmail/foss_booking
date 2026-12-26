// The standard Calendar view of Booking. The events come from the server (`foss_booking.visibility.get_events`):
// a Booking keeps UTC times, the view needs wall times of the system zone. Filters: those of the list (resource,
// service, item, status). An event is not draggable: a booking moves only through the booking core.
frappe.views.calendar["Booking"] = {
	field_map: { start: "start", end: "end", id: "name", title: "title", allDay: "allDay", status: "status" },
	filters: [
		{ fieldtype: "Link", fieldname: "resource", options: "Booking Resource", label: __("Resource") },
		{ fieldtype: "Link", fieldname: "offer", options: "Booking Offer", label: __("Service", null, "Booking") },
		{ fieldtype: "Link", fieldname: "item", options: "Item", label: __("Item") },
	],
	get_css_class(doc) {
		return doc.color;
	},
	get_events_method: "foss_booking.visibility.get_events",
};
