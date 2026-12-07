/* Desk: the description of a Datetime field is translated. Frappe's Datetime control appends the time zone to the
   description ("<text><br>Europe/Kyiv") and only then looks the whole string up in the translations, so no translation
   row of a description ever matches (the Rental period of a Sales Order, the fields of a Booking). The patch translates
   the text first and lets Frappe append the zone. */
(function (root) {
	"use strict";

	function patch(control) {
		var original = control.prototype.set_description;
		control.prototype.set_description = function () {
			if (this.df.description) {
				this.df.description = root.__(this.df.description, null, this.df.parent);
			}
			return original.apply(this, arguments);
		};
	}

	if (root.frappe && root.frappe.ui && root.frappe.ui.form && root.frappe.ui.form.ControlDatetime) {
		patch(root.frappe.ui.form.ControlDatetime);
	}
	if (typeof module !== "undefined") {
		module.exports = { patch: patch };
	}
})(typeof window !== "undefined" ? window : globalThis);
