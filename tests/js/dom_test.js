/* The picker component of public/js/rental_picker.js in a DOM (jsdom, needs `JSDOM_PATH`), against a fake server: the
   calendars, the keyboard, the time lists, the hidden fields the shop reads, the quote, the zone switch, the way back
   from the login and the failures. Usage: node dom_test.js <picker.html> <scenario>; the zone of the browser is the TZ
   of the process. The fake server knows the working week of the business zone: Monday to Friday, starts 08:00 to
   19:00, ends 09:00 to 20:00, at least 8 hours long. "Now" is 1 December 2026, 10:00 in Kyiv. */
"use strict";
var assert = require("assert");
var fs = require("fs");
var path = require("path");
var JSDOM = require(process.env.JSDOM_PATH).JSDOM;
var source = path.join(__dirname, "..", "..", "foss_booking", "public", "js", "rental_picker.js");
var pure = require(source);

var KYIV = "Europe/Kyiv";
var NOW = Date.parse("2026-12-01T08:00:00Z");
var MIN = 8 * 3600000;
var scenario = process.argv[3];
var html = fs.readFileSync(process.argv[2], "utf8");

function sleep(ms) {
	return new Promise(function (resolve) {
		setTimeout(resolve, ms);
	});
}

async function settle() {
	for (var i = 0; i < 6; i++) {
		await sleep(0);
	}
}

function monthDays(month) {
	var parts = month.split("-").map(Number);
	var count = new Date(Date.UTC(parts[0], parts[1], 0)).getUTCDate();
	var days = [];
	for (var day = 1; day <= count; day++) {
		var key = month + "-" + (day < 10 ? "0" : "") + day;
		if (key > pure.dayKey(NOW, KYIV) && pure.weekday(key) < 5) {
			days.push([key, pure.zoneMidnight(parts[0], parts[1], day, KYIV)]);
		}
	}
	return days;
}

function startsOf(month) {
	var out = {};
	monthDays(month).forEach(function (day) {
		out[day[0]] = [];
		for (var hour = 8; hour < 20; hour++) {
			out[day[0]].push(pure.stamp(day[1] + hour * 3600000));
		}
	});
	return out;
}

function endsOf(month, start) {
	var out = {};
	monthDays(month).forEach(function (day) {
		var list = [];
		for (var hour = 9; hour <= 20; hour++) {
			var at = day[1] + hour * 3600000;
			if (at >= start + MIN && at <= start + 744 * 3600000) {
				list.push(pure.stamp(at));
			}
		}
		if (list.length) {
			out[day[0]] = list;
		}
	});
	return out;
}

async function main() {
	var log = [];
	var held = []; /* the quote requests the "late" scenario keeps waiting: {resolve, reject} */
	/* the failures the server can answer with, as Frappe sends them: the reply of the function in "message" */
	var failure = { down: [500, { ok: false }], limited: [429, { ok: false, code: "rate_limited" }], missing: [404, { ok: false, code: "not_found" }] }[scenario];
	var query = scenario === "restore" ? "?start_date=2026-12-07&start_time=10:00&end_date=2026-12-09&end_time=10:00" : "";
	if (scenario === "gone") {
		query = "?start_date=2026-12-05&start_time=10:00&end_date=2026-12-09&end_time=10:00";
	}
	var dom = new JSDOM(html, { url: "https://shop.test/crane-50" + query, runScripts: "outside-only", pretendToBeVisual: true });
	var window = dom.window;
	var document = window.document;
	window.Date.now = function () {
		return NOW;
	};
	window.frappe = { session: { user: "buyer@example.com" }, csrf_token: "token" };
	window.fetch = function (url, options) {
		log.push({ url: url, options: options || {} });
		function answer(status, message) {
			return Promise.resolve({
				ok: status < 400,
				status: status,
				json: function () {
					return Promise.resolve({ message: message });
				},
			});
		}
		if (failure) {
			return answer(failure[0], failure[1]);
		}
		var at = new URL(url, "https://shop.test");
		if (at.pathname.endsWith("rental_days")) {
			var month = at.searchParams.get("month");
			var reply = { ok: true, zone: KYIV, month: month, first: "2026-12", last: "2028-12" };
			if (at.searchParams.get("start")) {
				reply.ends = endsOf(month, Date.parse(at.searchParams.get("start")));
			} else {
				reply.starts = startsOf(month);
			}
			return answer(200, reply);
		}
		if (scenario === "late" && at.pathname.endsWith("shop.quote")) {
			return new Promise(function (resolve, reject) {
				held.push({ resolve: resolve, reject: reject });
			});
		}
		return answer(200, { lines: ["Rental time: 1 d", "Billed: 24 h at $10 = $240"], free: true });
	};
	window.eval(fs.readFileSync(source, "utf8"));
	await settle();

	var root = document.querySelector("[data-fb-rental-picker]");
	var words = JSON.parse(root.getAttribute("data-fb-words"));
	var side = function (name) {
		var box = root.querySelector('[data-fb-when="' + name + '"]');
		return {
			button: box.querySelector("[data-fb-date]"),
			text: box.querySelector("[data-fb-date-text]"),
			select: box.querySelector("[data-fb-time]"),
			pop: box.querySelector("[data-fb-pop]"),
		};
	};
	var start = side("start");
	var end = side("end");
	var field = function (name) {
		return root.elements[name].value;
	};
	var day = function (pop, key) {
		return pop.querySelector('[data-fb-day="' + key + '"]');
	};
	var key = function (target, name, extra) {
		target.dispatchEvent(new window.KeyboardEvent("keydown", Object.assign({ key: name, bubbles: true, cancelable: true }, extra || {})));
	};
	var options = function (select) {
		return Array.prototype.map.call(select.querySelectorAll("option"), function (option) {
			return option.textContent;
		});
	};
	var asked = function (needle) {
		return log.filter(function (item) {
			return item.url.indexOf(needle) >= 0;
		});
	};

	if (scenario === "main") {
		assert.strictEqual(start.text.textContent, words.date);
		assert.ok(start.text.classList.contains("is-empty"));
		assert.ok(end.button.disabled && start.select.disabled && end.select.disabled);
		assert.ok(root.querySelector("[data-fb-zone]").hidden, "the zone line is hidden while the clocks agree");
		assert.strictEqual(log.length, 0, "nothing is asked before the visitor opens a calendar");

		/* the start calendar */
		start.button.click();
		await settle();
		assert.ok(!start.pop.hidden && start.button.getAttribute("aria-expanded") === "true");
		assert.strictEqual(start.pop.querySelector("table").getAttribute("role"), "grid");
		assert.strictEqual(start.pop.querySelector(".fb-month").textContent, "December 2026");
		assert.strictEqual(start.pop.querySelectorAll("[data-fb-day]").length, 31);
		assert.strictEqual(day(start.pop, "2026-12-01").getAttribute("aria-disabled"), "true", "a day in the past is grey");
		assert.strictEqual(day(start.pop, "2026-12-05").getAttribute("aria-disabled"), "true", "a Saturday is grey");
		assert.strictEqual(day(start.pop, "2026-12-07").getAttribute("aria-disabled"), null);
		assert.ok(/Monday, December 7, 2026, available/.test(day(start.pop, "2026-12-07").getAttribute("aria-label")));
		assert.ok(/not available/.test(day(start.pop, "2026-12-05").getAttribute("aria-label")));
		assert.ok(start.pop.querySelector('[data-fb-nav="-1"]').disabled, "no month before this one");
		assert.ok(!start.pop.querySelector('[data-fb-nav="1"]').disabled);
		assert.strictEqual(document.activeElement, day(start.pop, "2026-12-02"), "the first free day has the focus");
		assert.strictEqual(start.pop.querySelectorAll("[tabindex='0']").length, 1);
		assert.strictEqual(asked("rental_days").length, 1);
		assert.ok(/month=2026-12$/.test(asked("rental_days")[0].url) && !/start=/.test(asked("rental_days")[0].url));

		/* the keyboard */
		key(document.activeElement, "ArrowRight");
		assert.strictEqual(document.activeElement, day(start.pop, "2026-12-03"));
		assert.strictEqual(day(start.pop, "2026-12-02").getAttribute("tabindex"), "-1");
		key(document.activeElement, "ArrowDown");
		assert.strictEqual(document.activeElement, day(start.pop, "2026-12-10"));
		key(document.activeElement, "End");
		assert.strictEqual(document.activeElement, day(start.pop, "2026-12-13"));
		key(document.activeElement, "PageDown");
		await settle();
		assert.strictEqual(start.pop.querySelector(".fb-month").textContent, "January 2027");
		assert.strictEqual(document.activeElement, day(start.pop, "2027-01-13"));
		assert.ok(!start.pop.querySelector('[data-fb-nav="-1"]').disabled);
		key(document.activeElement, "PageUp");
		await settle();
		assert.strictEqual(start.pop.querySelector(".fb-month").textContent, "December 2026");
		key(document.activeElement, "PageUp"); /* before this month: stays */
		await settle();
		assert.strictEqual(start.pop.querySelector(".fb-month").textContent, "December 2026");
		start.pop.querySelector('[data-fb-nav="1"]').click();
		await settle();
		assert.strictEqual(start.pop.querySelector(".fb-month").textContent, "January 2027");
		assert.strictEqual(document.activeElement, start.pop.querySelector('[data-fb-nav="1"]'), "the month button keeps the focus");
		key(document.activeElement, "Escape");
		assert.ok(start.pop.hidden && start.button.getAttribute("aria-expanded") === "false");
		assert.strictEqual(document.activeElement, start.button);

		/* a grey day cannot be chosen, a free one can */
		start.button.click();
		await settle();
		day(start.pop, "2026-12-05").click();
		await settle();
		assert.ok(!start.pop.hidden && start.text.classList.contains("is-empty"));
		day(start.pop, "2026-12-07").click();
		await settle();
		assert.ok(start.pop.hidden);
		assert.strictEqual(start.text.textContent, "12/07/2026");
		assert.deepStrictEqual(options(start.select).slice(0, 3), ["--:--", "08:00", "09:00"]);
		assert.strictEqual(start.select.querySelectorAll("option").length, 13);
		assert.strictEqual(start.select.value, String(Date.parse("2026-12-07T06:00:00Z")));
		assert.strictEqual(document.activeElement, start.select);
		assert.deepStrictEqual([field("start_date"), field("start_time"), field("end_date"), field("end_time")], ["2026-12-07", "08:00", "", ""]);
		assert.ok(!end.button.disabled, "the end opens once the start is chosen");

		/* another time of the day */
		start.select.value = String(Date.parse("2026-12-07T08:00:00Z"));
		start.select.dispatchEvent(new window.Event("change", { bubbles: true }));
		await settle();
		assert.strictEqual(field("start_time"), "10:00");

		/* the end calendar knows the start: the ends are from 8 hours on */
		end.button.click();
		await settle();
		var ends = asked("start=");
		assert.strictEqual(ends.length, 1);
		assert.ok(ends[0].url.indexOf("start=2026-12-07T08%3A00%3A00Z") > 0);
		assert.ok(day(end.pop, "2026-12-07").classList.contains("is-start"));
		assert.strictEqual(day(end.pop, "2026-12-06").getAttribute("aria-disabled"), "true");
		assert.strictEqual(day(end.pop, "2026-12-08").getAttribute("aria-disabled"), null);
		assert.strictEqual(document.activeElement, day(end.pop, "2026-12-07"), "the first possible end day has the focus");
		day(end.pop, "2026-12-09").click();
		await settle();
		assert.strictEqual(end.text.textContent, "12/09/2026");
		assert.deepStrictEqual(options(end.select).slice(0, 3), ["--:--", "09:00", "10:00"]);
		assert.deepStrictEqual([field("end_date"), field("end_time")], ["2026-12-09", "10:00"], "the end takes the time of the start");

		/* the quote is asked once the period is complete, and only then */
		await sleep(400);
		var quotes = asked("foss_booking.shop.quote");
		assert.strictEqual(quotes.length, 1);
		assert.deepStrictEqual(JSON.parse(quotes[0].options.body), {
			item_code: "CRANE-25",
			_lang: "en",
			start_date: "2026-12-07",
			start_time: "10:00",
			end_date: "2026-12-09",
			end_time: "10:00",
		});
		assert.strictEqual(root.querySelector("[data-fb-quote]").querySelectorAll("p").length, 2);
		assert.ok(root.querySelector("[data-fb-error]").hidden);

		/* a new start that still allows the end keeps it; one that does not clears it */
		start.button.click();
		await settle();
		assert.strictEqual(day(start.pop, "2026-12-07").parentNode.getAttribute("aria-selected"), "true", "the chosen day is marked");
		assert.ok(day(start.pop, "2026-12-07").classList.contains("is-selected"));
		assert.strictEqual(document.activeElement, day(start.pop, "2026-12-07"), "the calendar opens on the chosen day");
		day(start.pop, "2026-12-08").click();
		await settle();
		assert.deepStrictEqual([field("start_date"), field("end_date"), field("end_time")], ["2026-12-08", "2026-12-09", "10:00"]);
		start.button.click();
		await settle();
		day(start.pop, "2026-12-09").click();
		await settle();
		assert.deepStrictEqual([field("start_date"), field("end_date"), field("end_time")], ["2026-12-09", "", ""]);
		assert.ok(end.text.classList.contains("is-empty") && end.select.disabled);
		await sleep(400);
		assert.strictEqual(root.querySelector("[data-fb-quote]").textContent, "", "no quote without a complete period");

		/* the button without a period says what is missing, and asks nothing */
		var before = log.length;
		root.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
		assert.strictEqual(root.querySelector("[data-fb-error]").textContent, words.choose);
		assert.strictEqual(log.length, before);

		/* a click outside closes the open calendar */
		start.button.click();
		await settle();
		document.body.dispatchEvent(new window.MouseEvent("pointerdown", { bubbles: true }));
		assert.ok(start.pop.hidden);
	} else if (scenario === "late") {
		var quoteBox = root.querySelector("[data-fb-quote]");
		var errorBox = root.querySelector("[data-fb-error]");
		var reply = {
			ok: true,
			status: 200,
			json: function () {
				return Promise.resolve({ message: { lines: ["Rental time: 1 d"], free: true } });
			},
		};
		start.button.click();
		await settle();
		day(start.pop, "2026-12-07").click();
		await settle();
		end.button.click();
		await settle();
		day(end.pop, "2026-12-09").click();
		await settle();
		await sleep(400);
		assert.strictEqual(held.length, 1, "the quote of the complete period is asked and waits");
		/* the period is made incomplete (a later start clears the end) while that answer is on its way */
		start.button.click();
		await settle();
		day(start.pop, "2026-12-09").click();
		await settle();
		await sleep(400);
		assert.strictEqual(field("end_date"), "");
		held[0].resolve(reply);
		await settle();
		assert.strictEqual(quoteBox.textContent, "", "the late answer of the earlier period is not shown");
		/* a request that fails (network) is told, not left silent */
		end.button.click();
		await settle();
		day(end.pop, "2026-12-11").click();
		await settle();
		await sleep(400);
		assert.strictEqual(held.length, 2);
		held[1].reject(new Error("network"));
		await settle();
		assert.strictEqual(errorBox.textContent, root.getAttribute("data-fb-failed"));
		assert.ok(!errorBox.hidden && quoteBox.textContent === "");
		/* and the next period is quoted again */
		end.select.value = end.select.options[2].value;
		end.select.dispatchEvent(new window.Event("change", { bubbles: true }));
		await settle();
		await sleep(400);
		assert.strictEqual(held.length, 3);
		held[2].resolve(reply);
		await settle();
		assert.strictEqual(quoteBox.querySelectorAll("p").length, 1);
		assert.ok(errorBox.hidden);
	} else if (scenario === "language") {
		var uk = root.getAttribute("data-lang") === "uk";
		start.button.click();
		await settle();
		assert.strictEqual(start.pop.querySelector(".fb-month").textContent, uk ? "грудень 2026" : "декабрь 2026");
		assert.strictEqual(start.pop.querySelector("th").textContent, "пн");
		assert.ok(new RegExp(uk ? "понеділок, 7 грудня 2026.*, доступно$" : "понедельник, 7 декабря 2026.*, доступно$").test(day(start.pop, "2026-12-07").getAttribute("aria-label")));
		assert.ok(/недоступно$/.test(day(start.pop, "2026-12-05").getAttribute("aria-label")));
		day(start.pop, "2026-12-07").click();
		await settle();
		assert.strictEqual(start.text.textContent, "07.12.2026");
		assert.strictEqual(start.select.selectedOptions[0].textContent, "08:00");
		assert.strictEqual(field("start_date"), "2026-12-07");
	} else if (scenario === "zone") {
		var line = root.querySelector("[data-fb-zone]");
		assert.ok(!line.hidden, "the clocks differ: the line shows");
		var note = line.querySelector(".fb-zone-btn");
		assert.strictEqual(note.textContent, "Time in Kyiv");
		assert.ok(line.querySelector(".fb-zone-choice").hidden);
		note.click();
		assert.ok(!line.querySelector(".fb-zone-choice").hidden && note.getAttribute("aria-expanded") === "true");
		assert.strictEqual(line.querySelectorAll("input[type=radio]").length, 2);
		assert.deepStrictEqual(
			Array.prototype.map.call(line.querySelectorAll("label"), function (label) {
				return label.textContent;
			}),
			["Business time", "My time"]
		);
		start.button.click();
		await settle();
		day(start.pop, "2026-12-07").click();
		await settle();
		assert.strictEqual(options(start.select)[1], "08:00");
		line.querySelectorAll("input[type=radio]")[1].click();
		await settle();
		assert.strictEqual(note.textContent, "My time");
		assert.ok(line.querySelector(".fb-zone-choice").hidden);
		assert.strictEqual(options(start.select)[1], "06:00", "the same instant, shown in the time of the browser");
		assert.strictEqual(start.select.value, String(Date.parse("2026-12-07T06:00:00Z")));
		assert.strictEqual(field("start_time"), "08:00", "the field of the shop stays the wall clock of the business");
		start.button.click();
		await settle();
		day(start.pop, "2026-12-08").click();
		await settle();
		assert.deepStrictEqual([field("start_date"), field("start_time")], ["2026-12-08", "08:00"]);
		assert.strictEqual(options(start.select)[1], "06:00");
		line.querySelectorAll("input[type=radio]")[0].click();
		await settle();
		assert.strictEqual(note.textContent, "Time in Kyiv");
		assert.strictEqual(options(start.select)[1], "08:00");
	} else if (scenario === "restore") {
		assert.deepStrictEqual(
			[field("start_date"), field("start_time"), field("end_date"), field("end_time")],
			["2026-12-07", "10:00", "2026-12-09", "10:00"]
		);
		assert.strictEqual(start.text.textContent, "12/07/2026");
		assert.strictEqual(end.text.textContent, "12/09/2026");
		assert.strictEqual(start.select.selectedOptions[0].textContent, "10:00");
		await sleep(400);
		assert.strictEqual(asked("foss_booking.shop.quote").length, 1);
	} else if (scenario === "gone") {
		assert.strictEqual(root.querySelector("[data-fb-error]").textContent, words.gone);
		assert.deepStrictEqual([field("start_date"), field("end_date")], ["", ""]);
		assert.ok(start.text.classList.contains("is-empty"));
	} else if (failure) {
		start.button.click();
		await settle();
		assert.strictEqual(root.querySelector("[data-fb-error]").textContent, root.getAttribute("data-fb-failed"));
		assert.ok(start.pop.hidden && start.button.getAttribute("aria-expanded") === "false");
	} else {
		throw new Error("unknown scenario " + scenario);
	}
	window.close();
}

main().then(
	function () {
		console.log("ok " + scenario);
	},
	function (error) {
		console.error("FAIL " + scenario + "\n" + error.stack);
		process.exit(1);
	}
);
