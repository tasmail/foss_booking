frappe.provide("frappe.dashboards.chart_sources");

frappe.dashboards.chart_sources["Bookings by Specialist"] = {
	method: "foss_booking.reports.charts.by_specialist",
	filters: [],
};
