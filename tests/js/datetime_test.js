/* public/js/datetime_description.js against a stand-in of Frappe's Datetime control: `set_description` is copied from
   Frappe (the zone is appended to the description, which is then translated as a whole by `__` in the base class). */
"use strict";
var assert = require("assert");
var path = require("path");
var ZONE = "Europe/Kyiv";
var UK = {
	"Applies to every rental line.": "Діє для кожного рядка оренди.",
	"Applies to every rental line.:Sales Order": "Діє для кожного рядка оренди (замовлення).",
};

global.__ = function (text, replace, context) {
	if (context && UK[text + ":" + context]) return UK[text + ":" + context];
	return UK[text] || text;
};

function Control(df) {
	this.df = df;
	this.shown = null;
}
Control.prototype.get_user_time_zone = function () {
	return ZONE;
};
Control.prototype.set_description = function () {
	var description = this.df.description;
	if (!description) {
		this.df.description = ZONE;
	} else if (!description.includes(ZONE)) {
		this.df.description += "<br>" + ZONE;
	}
	this.shown = global.__(this.df.description, null, this.df.parent); /* the base class translates the whole string */
};

var tools = require(path.join(__dirname, "..", "..", "foss_booking", "public", "js", "datetime_description.js"));
tools.patch(Control);

function render(df, times) {
	var control = new Control(df);
	for (var i = 0; i < (times || 1); i++) control.set_description();
	return control.shown;
}

assert.strictEqual(render({ description: "Applies to every rental line." }), "Діє для кожного рядка оренди.<br>" + ZONE);
/* the same control rendered again (a refresh): the zone is not added twice and the text stays translated */
assert.strictEqual(render({ description: "Applies to every rental line." }, 3), "Діє для кожного рядка оренди.<br>" + ZONE);
/* the context of the translation is the DocType of the field */
assert.strictEqual(
	render({ description: "Applies to every rental line.", parent: "Sales Order" }),
	"Діє для кожного рядка оренди (замовлення).<br>" + ZONE
);
/* a text without a translation, and a field without a description, are shown as before */
assert.strictEqual(render({ description: "No row." }), "No row.<br>" + ZONE);
assert.strictEqual(render({}), ZONE);
console.log("ok");
