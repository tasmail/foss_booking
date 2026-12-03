frappe.provide("frappe.dashboards.chart_sources");

frappe.dashboards.chart_sources["Bookings per Day"] = {
	method: "foss_booking.reports.charts.per_day",
	filters: [],
};
