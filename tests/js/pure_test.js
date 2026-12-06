/* The pure helpers of public/js/rental_picker.js, run with node (no document, no network): the zones and the clock
   changes of Europe/Kyiv, the month grid, the grouping of instants by the shown zone, the keys of the calendar. */
"use strict";
var assert = require("assert");
var path = require("path");
var pure = require(path.join(__dirname, "..", "..", "foss_booking", "public", "js", "rental_picker.js"));

var KYIV = "Europe/Kyiv";
var tests = [];
function test(name, body) {
	tests.push([name, body]);
}
function utc(text) {
	return Date.parse(text);
}

test("a day and a time are read in the zone asked for", function () {
	assert.strictEqual(pure.dayKey(utc("2027-03-27T22:00:00Z"), KYIV), "2027-03-28");
	assert.strictEqual(pure.timeKey(utc("2027-03-27T22:00:00Z"), KYIV), "00:00");
	assert.strictEqual(pure.timeKey(utc("2027-03-28T00:59:00Z"), KYIV), "02:59");
	assert.strictEqual(pure.timeKey(utc("2027-03-28T01:00:00Z"), KYIV), "04:00"); /* 03:00 does not exist */
	assert.strictEqual(pure.timeKey(utc("2027-10-31T00:30:00Z"), KYIV), "03:30");
	assert.strictEqual(pure.timeKey(utc("2027-10-31T01:30:00Z"), KYIV), "03:30"); /* the repeated hour */
	assert.strictEqual(pure.timeKey(utc("2026-12-07T23:30:00Z"), "UTC"), "23:30");
	assert.strictEqual(pure.timeKey(utc("2026-12-08T00:00:00Z"), KYIV), "02:00");
	assert.strictEqual(pure.timeKey(utc("2026-12-07T22:00:00Z"), KYIV), "00:00"); /* midnight is 00:00, never 24:00 */
});

test("the offset of a zone follows its clock changes", function () {
	assert.strictEqual(pure.offsetMinutes(utc("2026-12-07T12:00:00Z"), KYIV), 120);
	assert.strictEqual(pure.offsetMinutes(utc("2027-07-07T12:00:00Z"), KYIV), 180);
	assert.strictEqual(pure.offsetMinutes(utc("2026-12-07T12:00:00Z"), "America/New_York"), -300);
	assert.strictEqual(pure.offsetMinutes(utc("2026-12-07T12:00:00Z"), "Asia/Kolkata"), 330);
	assert.strictEqual(pure.offsetMinutes(utc("2026-12-07T12:00:00.750Z"), "UTC"), 0);
});

test("the first instant of a local day, also over a clock change", function () {
	assert.strictEqual(pure.zoneMidnight(2026, 12, 7, KYIV), utc("2026-12-06T22:00:00Z"));
	assert.strictEqual(pure.zoneMidnight(2027, 3, 28, KYIV), utc("2027-03-27T22:00:00Z"));
	assert.strictEqual(pure.zoneMidnight(2027, 3, 29, KYIV), utc("2027-03-28T21:00:00Z"));
	assert.strictEqual(pure.zoneMidnight(2027, 10, 31, KYIV), utc("2027-10-30T21:00:00Z"));
	assert.strictEqual(pure.zoneMidnight(2027, 11, 1, KYIV), utc("2027-10-31T22:00:00Z")); /* the day of 25 hours */
});

test("a month of a zone runs from its first to its last millisecond", function () {
	var span = pure.monthSpan(2027, 3, KYIV);
	assert.strictEqual(span[0], utc("2027-02-28T22:00:00Z"));
	assert.strictEqual(span[1], utc("2027-03-31T20:59:59.999Z")); /* the month has 31 days less one hour */
	assert.strictEqual(pure.monthSpan(2026, 12, "UTC")[1], utc("2026-12-31T23:59:59.999Z"));
});

test("the months of the business that a month of the display touches", function () {
	assert.deepStrictEqual(pure.keysCovering(2026, 12, KYIV, KYIV), ["2026-12"]);
	assert.deepStrictEqual(pure.keysCovering(2026, 12, "America/New_York", KYIV), ["2026-12", "2027-01"]);
	assert.deepStrictEqual(pure.keysCovering(2026, 12, "Asia/Tokyo", KYIV), ["2026-11", "2026-12"]);
	assert.deepStrictEqual(pure.keysCovering(2026, 12, "UTC", "UTC"), ["2026-12"]);
});

test("the month grid starts on Monday and holds only the days of the month", function () {
	var december = pure.monthGrid(2026, 12); /* 1 December 2026 is a Tuesday */
	assert.strictEqual(december.length, 5);
	assert.deepStrictEqual(december[0].slice(0, 3), [null, "2026-12-01", "2026-12-02"]);
	assert.deepStrictEqual(december[4].slice(3, 6), ["2026-12-31", null, null]);
	var february = pure.monthGrid(2027, 2); /* 1 February 2027 is a Monday, 28 days */
	assert.strictEqual(february.length, 4);
	assert.strictEqual(february[0][0], "2027-02-01");
	assert.strictEqual(february[3][6], "2027-02-28");
	assert.strictEqual(pure.monthGrid(2028, 2).flat().filter(Boolean).length, 29);
	pure.monthGrid(2026, 11).forEach(function (week) {
		assert.strictEqual(week.length, 7);
	});
});

test("the instants are grouped by their date in the shown zone", function () {
	var list = [utc("2026-12-07T22:30:00Z"), utc("2026-12-07T06:00:00Z"), utc("2026-12-07T21:30:00Z")];
	var kyiv = pure.group(list, KYIV);
	assert.deepStrictEqual(Object.keys(kyiv), ["2026-12-07", "2026-12-08"]);
	assert.deepStrictEqual(kyiv["2026-12-07"], [utc("2026-12-07T06:00:00Z"), utc("2026-12-07T21:30:00Z")]);
	assert.deepStrictEqual(Object.keys(pure.group(list, "UTC")), ["2026-12-07"]);
	assert.deepStrictEqual(pure.group([], KYIV), {});
});

test("two zones are the same clock when they never differ over a year", function () {
	var now = utc("2026-12-07T12:00:00Z");
	assert.strictEqual(pure.sameClock(KYIV, KYIV, now), true);
	assert.strictEqual(pure.sameClock(KYIV, "Europe/Kiev", now), true); /* the old name of the same zone */
	assert.strictEqual(pure.sameClock(KYIV, "Europe/Chisinau", now), true);
	assert.strictEqual(pure.sameClock(KYIV, "Europe/Warsaw", now), false);
	assert.strictEqual(pure.sameClock(KYIV, "UTC", now), false);
	assert.strictEqual(pure.sameClock(KYIV, "Not/AZone", now), false);
});

test("the keys of the calendar grid", function () {
	assert.strictEqual(pure.moveFrom("2026-12-07", "ArrowRight"), "2026-12-08");
	assert.strictEqual(pure.moveFrom("2026-12-01", "ArrowLeft"), "2026-11-30");
	assert.strictEqual(pure.moveFrom("2026-12-31", "ArrowDown"), "2027-01-07");
	assert.strictEqual(pure.moveFrom("2026-12-07", "ArrowUp"), "2026-11-30");
	assert.strictEqual(pure.moveFrom("2026-12-09", "Home"), "2026-12-07"); /* Wednesday to Monday */
	assert.strictEqual(pure.moveFrom("2026-12-09", "End"), "2026-12-13");
	assert.strictEqual(pure.moveFrom("2027-03-31", "PageUp"), "2027-02-28"); /* the day is kept as far as it exists */
	assert.strictEqual(pure.moveFrom("2026-12-15", "PageDown"), "2027-01-15");
	assert.strictEqual(pure.moveFrom("2026-12-15", "PageDown", true), "2027-12-15");
	assert.strictEqual(pure.moveFrom("2026-12-15", "a"), null);
	assert.strictEqual(pure.moveFrom("2026-12-15", "Enter"), null);
	assert.strictEqual(pure.weekday("2026-12-07"), 0);
	assert.strictEqual(pure.weekday("2026-12-13"), 6);
	assert.strictEqual(pure.addDays("2028-02-28", 1), "2028-02-29");
});

test("dates follow the language of the page", function () {
	var ms = utc("2026-12-07T12:00:00Z");
	assert.strictEqual(pure.formatDate(ms, KYIV, "uk"), "07.12.2026");
	assert.strictEqual(pure.formatDate(ms, KYIV, "ru"), "07.12.2026");
	assert.strictEqual(pure.formatDate(ms, KYIV, "en"), "12/07/2026");
	assert.strictEqual(pure.formatDate(utc("2026-12-07T23:30:00Z"), KYIV, "uk"), "08.12.2026"); /* the shown zone decides */
	assert.strictEqual(pure.formatDate(utc("2026-12-07T23:30:00Z"), "UTC", "uk"), "07.12.2026");
	assert.strictEqual(pure.monthTitle(2026, 12, "uk"), "грудень 2026");
	assert.strictEqual(pure.monthTitle(2026, 12, "ru"), "декабрь 2026");
	assert.strictEqual(pure.monthTitle(2026, 12, "en"), "December 2026");
	assert.strictEqual(pure.weekdayNames("en")[0], "Mon");
	assert.strictEqual(pure.weekdayNames("en")[6], "Sun");
	assert.strictEqual(pure.weekdayNames("uk").length, 7);
	assert.ok(/грудня/.test(pure.formatDay("2026-12-07", "uk")) && /понеділок/.test(pure.formatDay("2026-12-07", "uk")));
	assert.ok(/December/.test(pure.formatDay("2026-12-07", "en")));
});

test("an instant goes over the wire as a UTC stamp and back", function () {
	var ms = utc("2026-12-07T06:00:00Z");
	assert.strictEqual(pure.stamp(ms), "2026-12-07T06:00:00Z");
	assert.strictEqual(pure.parseStamp("2026-12-07T06:00:00Z"), ms);
	assert.strictEqual(pure.parseStamp("not a date"), null);
	assert.strictEqual(pure.shiftMonth(2026, 12, 1).year, 2027);
	assert.strictEqual(pure.shiftMonth(2026, 1, -1).month, 12);
});

var failed = 0;
tests.forEach(function (entry) {
	try {
		entry[1]();
	} catch (error) {
		failed += 1;
		console.error("FAIL " + entry[0] + "\n" + error.stack);
	}
});
console.log(tests.length - failed + " passed, " + failed + " failed");
process.exit(failed ? 1 : 0);
