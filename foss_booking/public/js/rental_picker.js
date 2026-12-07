/* Online Booking: the rental period picker on the Webshop page of a rental product (`shop.py`, `shop_logic.picker_html`).
   Two date fields (start, end) each open a month calendar; the days and the times come from `rental_days`
   (`pages/api.py`): a day the product cannot be rented on is grey and cannot be chosen, the times are those of the
   working hours on the step of the product. Times are shown in the zone of the business; when the visitor's own zone
   differs, a thin line lets the visitor switch the display to the time of the browser. Everything is kept as UTC
   instants; the four fields `start_date`, `start_time`, `end_date`, `end_time` hold the wall clock of the business
   zone, as the server reads them. A complete period asks `foss_booking.shop.quote` and writes its lines into
   [data-fb-quote] as text; the button puts the period into the cart (`foss_booking.shop.add_to_cart`) and opens the
   cart. A guest is sent to the login and comes back to this page with the period filled in (the shop cart needs a
   customer account). Nothing is written as markup: every text of the server or of a visitor is set as text. */
(function () {
	"use strict";

	/* --- pure helpers: no document; the unit tests of the app load this file with node and call them --- */

	var formats = {};

	function partsFormat(zone) {
		if (!formats[zone]) {
			formats[zone] = new Intl.DateTimeFormat("en-CA", {
				timeZone: zone,
				hourCycle: "h23",
				year: "numeric",
				month: "2-digit",
				day: "2-digit",
				hour: "2-digit",
				minute: "2-digit",
				second: "2-digit",
			});
		}
		return formats[zone];
	}

	function parts(ms, zone) {
		var out = {};
		partsFormat(zone)
			.formatToParts(new Date(ms))
			.forEach(function (part) {
				if (part.type !== "literal") {
					out[part.type] = parseInt(part.value, 10);
				}
			});
		out.hour = out.hour % 24;
		return out;
	}

	function pad(number) {
		return (number < 10 ? "0" : "") + number;
	}

	function dayKey(ms, zone) {
		var p = parts(ms, zone);
		return p.year + "-" + pad(p.month) + "-" + pad(p.day);
	}

	function timeKey(ms, zone) {
		var p = parts(ms, zone);
		return pad(p.hour) + ":" + pad(p.minute);
	}

	function offsetMinutes(ms, zone) {
		var p = parts(ms, zone);
		var whole = ms - (((ms % 1000) + 1000) % 1000);
		return Math.round((Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - whole) / 60000);
	}

	function zoneMidnight(year, month, day, zone) {
		var guess = Date.UTC(year, month - 1, day);
		var first = guess - offsetMinutes(guess, zone) * 60000;
		return guess - offsetMinutes(first, zone) * 60000;
	}

	function shiftMonth(year, month, delta) {
		var index = year * 12 + month - 1 + delta;
		return { year: Math.floor(index / 12), month: (((index % 12) + 12) % 12) + 1 };
	}

	function monthKey(year, month) {
		return year + "-" + pad(month);
	}

	function monthSpan(year, month, zone) {
		var next = shiftMonth(year, month, 1);
		return [zoneMidnight(year, month, 1, zone), zoneMidnight(next.year, next.month, 1, zone) - 1];
	}

	/* the months of the business zone that a month of the display zone touches (the server answers by business month) */
	function keysCovering(year, month, display, business) {
		var span = monthSpan(year, month, display);
		var first = dayKey(span[0], business).slice(0, 7);
		var last = dayKey(span[1], business).slice(0, 7);
		return first === last ? [first] : [first, last];
	}

	function addDays(key, number) {
		var at = key.split("-");
		var moved = new Date(Date.UTC(+at[0], +at[1] - 1, +at[2] + number));
		return moved.getUTCFullYear() + "-" + pad(moved.getUTCMonth() + 1) + "-" + pad(moved.getUTCDate());
	}

	function weekday(key) {
		var at = key.split("-");
		return (new Date(Date.UTC(+at[0], +at[1] - 1, +at[2])).getUTCDay() + 6) % 7; /* Monday is 0 */
	}

	/* the weeks of a month, Monday first: a cell is a day key or null outside the month */
	function monthGrid(year, month) {
		var cells = [];
		var count = new Date(Date.UTC(year, month, 0)).getUTCDate();
		var lead = weekday(monthKey(year, month) + "-01");
		var day;
		for (day = 0; day < lead; day++) {
			cells.push(null);
		}
		for (day = 1; day <= count; day++) {
			cells.push(monthKey(year, month) + "-" + pad(day));
		}
		while (cells.length % 7) {
			cells.push(null);
		}
		var weeks = [];
		for (day = 0; day < cells.length; day += 7) {
			weeks.push(cells.slice(day, day + 7));
		}
		return weeks;
	}

	/* the instants (ms) grouped by their date in a zone: {"2026-12-07": [ms, ...]}, each list ascending */
	function group(list, zone) {
		var days = {};
		list.slice()
			.sort(function (a, b) {
				return a - b;
			})
			.forEach(function (ms) {
				var key = dayKey(ms, zone);
				(days[key] = days[key] || []).push(ms);
			});
		return days;
	}

	/* whether two zones show the same clock all year (a renamed zone, `Europe/Kiev` and `Europe/Kyiv`, is the same) */
	function sameClock(first, second, now) {
		if (first === second) {
			return true;
		}
		try {
			for (var step = 0; step < 14; step++) {
				var at = now + step * 27 * 86400000;
				if (offsetMinutes(at, first) !== offsetMinutes(at, second)) {
					return false;
				}
			}
			return true;
		} catch (ignored) {
			return false;
		}
	}

	function stamp(ms) {
		return new Date(ms).toISOString().slice(0, 19) + "Z";
	}

	function parseStamp(text) {
		var ms = Date.parse(text);
		return isNaN(ms) ? null : ms;
	}

	/* dates by the language of the page: 07.12.2026 (uk, ru), 12/07/2026 (en) */
	function formatDate(ms, zone, lang) {
		return new Intl.DateTimeFormat(lang, {
			timeZone: zone,
			day: "2-digit",
			month: "2-digit",
			year: "numeric",
		}).format(new Date(ms));
	}

	function formatDay(key, lang) {
		var at = key.split("-");
		return new Intl.DateTimeFormat(lang, {
			timeZone: "UTC",
			weekday: "long",
			day: "numeric",
			month: "long",
			year: "numeric",
		}).format(new Date(Date.UTC(+at[0], +at[1] - 1, +at[2])));
	}

	function monthTitle(year, month, lang) {
		var found = {};
		new Intl.DateTimeFormat(lang, { timeZone: "UTC", month: "long", year: "numeric" })
			.formatToParts(new Date(Date.UTC(year, month - 1, 1)))
			.forEach(function (part) {
				found[part.type] = part.value;
			});
		return found.month + " " + found.year;
	}

	function weekdayNames(lang) {
		var names = [];
		for (var day = 0; day < 7; day++) {
			names.push(
				new Intl.DateTimeFormat(lang, { timeZone: "UTC", weekday: "short" }).format(
					new Date(Date.UTC(2024, 0, 1 + day)) /* 1 January 2024 is a Monday */
				)
			);
		}
		return names;
	}

	/* where the arrow keys of the calendar go from a day: a day key, or the month for PageUp and PageDown */
	function moveFrom(key, name, shift) {
		var at = key.split("-");
		var month;
		switch (name) {
			case "ArrowLeft":
				return addDays(key, -1);
			case "ArrowRight":
				return addDays(key, 1);
			case "ArrowUp":
				return addDays(key, -7);
			case "ArrowDown":
				return addDays(key, 7);
			case "Home":
				return addDays(key, -weekday(key));
			case "End":
				return addDays(key, 6 - weekday(key));
			case "PageUp":
			case "PageDown":
				month = shiftMonth(+at[0], +at[1], (name === "PageUp" ? -1 : 1) * (shift ? 12 : 1));
				var last = new Date(Date.UTC(month.year, month.month, 0)).getUTCDate();
				return monthKey(month.year, month.month) + "-" + pad(Math.min(+at[2], last));
			default:
				return null;
		}
	}

	var pure = {
		addDays: addDays,
		dayKey: dayKey,
		formatDate: formatDate,
		formatDay: formatDay,
		group: group,
		keysCovering: keysCovering,
		monthGrid: monthGrid,
		monthSpan: monthSpan,
		monthTitle: monthTitle,
		moveFrom: moveFrom,
		offsetMinutes: offsetMinutes,
		parseStamp: parseStamp,
		sameClock: sameClock,
		shiftMonth: shiftMonth,
		stamp: stamp,
		timeKey: timeKey,
		weekday: weekday,
		weekdayNames: weekdayNames,
		zoneMidnight: zoneMidnight,
	};
	if (typeof module === "object" && module.exports) {
		module.exports = pure;
		return;
	}

	/* --- the component --- */

	var root = document.querySelector("[data-fb-rental-picker]");
	if (!root) {
		return;
	}
	var NAMES = ["start_date", "start_time", "end_date", "end_time"];
	var CACHE_MS = 60000;
	var words = {};
	try {
		words = JSON.parse(root.getAttribute("data-fb-words") || "{}");
	} catch (ignored) {
		/* the words stay empty: the fields still work */
	}
	var cfg = {
		item: root.getAttribute("data-item-code"),
		lang: root.getAttribute("data-lang") || "en",
		zone: root.getAttribute("data-zone"),
		days: root.getAttribute("data-days-url"),
		hours: parseInt(root.getAttribute("data-max-hours"), 10) || 744,
	};
	var quote = root.querySelector("[data-fb-quote]");
	var error = root.querySelector("[data-fb-error]");
	var live = root.querySelector("[data-fb-live]");
	var button = root.querySelector("[data-fb-add]");
	var timer = null;
	var asked = 0;
	var browser = "";
	try {
		browser = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
	} catch (ignored) {
		/* no browser zone: the times stay in the business zone */
	}
	var display = cfg.zone; /* the zone the times are shown in */
	var state = { start: null, end: null }; /* instants (ms) */
	var store = {};
	var bounds = null;
	var current = null; /* the open calendar: {side, year, month, days, focus, pending} */
	var sides = {};
	["start", "end"].forEach(function (side) {
		var box = root.querySelector('[data-fb-when="' + side + '"]');
		sides[side] = {
			box: box,
			button: box.querySelector("[data-fb-date]"),
			text: box.querySelector("[data-fb-date-text]"),
			select: box.querySelector("[data-fb-time]"),
			pop: box.querySelector("[data-fb-pop]"),
			filled: 0,
		};
	});

	function el(tag, attributes, text) {
		var node = document.createElement(tag);
		Object.keys(attributes || {}).forEach(function (name) {
			node.setAttribute(name, attributes[name]);
		});
		if (text !== undefined) {
			node.textContent = text;
		}
		return node;
	}

	function fill(template, value) {
		return String(template || "").replace("{0}", value);
	}

	function lines(element, texts) {
		element.textContent = "";
		texts.forEach(function (text) {
			var line = document.createElement("p");
			line.className = "mb-1";
			line.textContent = text;
			element.appendChild(line);
		});
	}

	function fail(text) {
		error.textContent = text || "";
		error.hidden = !text;
	}

	function broke() {
		fail(root.getAttribute("data-fb-failed"));
	}

	function plain(html) {
		/* an inert document: nothing in the message runs */
		return new DOMParser().parseFromString(String(html), "text/html").body.textContent || "";
	}

	function message(body) {
		try {
			var list = JSON.parse(body._server_messages || "[]").map(function (item) {
				return plain(JSON.parse(item).message || "");
			});
			if (list.length) {
				return list.join(" ");
			}
		} catch (ignored) {
			/* not a Frappe answer: the generic text below */
		}
		return root.getAttribute("data-fb-failed") || "";
	}

	function user() {
		var session = window.frappe && window.frappe.session;
		return (session && session.user) || "Guest";
	}

	function post(method, args) {
		var token = (window.frappe && window.frappe.csrf_token) || "";
		return fetch("/api/method/" + method, {
			method: "POST",
			credentials: "same-origin",
			headers: {
				Accept: "application/json",
				"Content-Type": "application/json",
				"X-Frappe-CSRF-Token": token,
			},
			body: JSON.stringify(args),
		}).then(function (response) {
			return response
				.json()
				.catch(function () {
					return {};
				})
				.then(function (body) {
					return { ok: response.ok, body: body };
				});
		});
	}

	/* --- the days from the server --- */

	/* the instants (ms) of a business month: the starts, or for the end side the ends of the chosen start */
	function request(side, month) {
		var key = side + "|" + (side === "end" ? state.start : "") + "|" + month;
		var kept = store[key];
		if (kept && Date.now() - kept.at < CACHE_MS) {
			return kept.promise;
		}
		var query = "?item_code=" + encodeURIComponent(cfg.item) + "&month=" + month;
		if (side === "end") {
			query += "&start=" + encodeURIComponent(stamp(state.start));
		}
		var promise = fetch(cfg.days + query, {
			credentials: "same-origin",
			headers: { Accept: "application/json" },
		})
			.then(function (response) {
				return response.json().then(function (body) {
					/* Frappe sends the return value of a whitelisted function as {"message": value} */
					body = (body && body.message) || body;
					if (!response.ok || !body || body.ok === false) {
						throw new Error("rental_days");
					}
					return body;
				});
			})
			.then(function (body) {
				bounds = { first: body.first, last: body.last };
				var list = [];
				var found = body[side === "end" ? "ends" : "starts"] || {};
				Object.keys(found).forEach(function (day) {
					found[day].forEach(function (text) {
						list.push(parseStamp(text));
					});
				});
				return list;
			});
		store[key] = { at: Date.now(), promise: promise };
		promise.catch(function () {
			delete store[key];
		});
		return promise;
	}

	/* the instants of a month of the shown zone, grouped by their date in it */
	function monthDays(side, year, month) {
		return Promise.all(
			keysCovering(year, month, display, cfg.zone).map(function (key) {
				return request(side, key);
			})
		).then(function (lists) {
			return group(Array.prototype.concat.apply([], lists), display);
		});
	}

	/* the first and the last month a calendar can show, as year * 12 + month */
	function limits(side) {
		var first;
		var last;
		var at;
		if (side === "end") {
			first = parts(state.start, display);
			last = parts(state.start + cfg.hours * 3600000, display);
		} else {
			first = parts(Date.now(), display);
			if (bounds) {
				at = bounds.last.split("-");
				last = parts(monthSpan(+at[0], +at[1], cfg.zone)[1], display);
			}
		}
		return {
			min: first.year * 12 + first.month,
			max: last ? last.year * 12 + last.month : Infinity,
		};
	}

	/* --- the fields --- */

	function bizFields(ms) {
		return { date: dayKey(ms, cfg.zone), time: timeKey(ms, cfg.zone) };
	}

	function setFields() {
		var ready = state.start && state.end && state.end > state.start;
		var start = state.start ? bizFields(state.start) : { date: "", time: "" };
		var end = ready ? bizFields(state.end) : { date: "", time: "" };
		root.elements.start_date.value = start.date;
		root.elements.start_time.value = start.time;
		root.elements.end_date.value = end.date;
		root.elements.end_time.value = end.time;
		schedule();
	}

	/* the date button and the time list of a side from its instant */
	function sync(side) {
		var ui = sides[side];
		var ms = state[side];
		var number = ++ui.filled;
		ui.text.textContent = ms ? formatDate(ms, display, cfg.lang) : words.date || "";
		ui.text.classList.toggle("is-empty", !ms);
		ui.button.disabled = side === "end" && !state.start;
		ui.select.textContent = "";
		ui.select.appendChild(el("option", { value: "" }, "--:--"));
		ui.select.disabled = true;
		if (!ms) {
			return Promise.resolve();
		}
		var at = parts(ms, display);
		return monthDays(side, at.year, at.month)
			.then(function (days) {
				if (number !== ui.filled) {
					return;
				}
				(days[dayKey(ms, display)] || []).forEach(function (item) {
					ui.select.appendChild(el("option", { value: String(item) }, timeKey(item, display)));
				});
				ui.select.value = String(ms);
				ui.select.disabled = false;
			})
			.catch(broke);
	}

	function syncAll() {
		return Promise.all([sync("start"), sync("end")]);
	}

	var changes = 0;

	/* a new start or end; the end chosen before stays when the new start can still end there */
	function pick(side, ms) {
		state[side] = ms;
		if (side === "end") {
			setFields();
			return sync("end");
		}
		var number = ++changes;
		var kept = state.end;
		state.end = null;
		setFields();
		var done = syncAll();
		if (kept) {
			request("end", dayKey(kept, cfg.zone).slice(0, 7))
				.then(function (list) {
					if (number === changes && list.indexOf(kept) >= 0) {
						state.end = kept;
						setFields();
						sync("end");
					}
				})
				.catch(broke);
		}
		return done;
	}

	/* --- the calendar --- */

	function closePop(back) {
		if (!current) {
			return;
		}
		var ui = sides[current.side];
		ui.pop.hidden = true;
		ui.pop.textContent = "";
		ui.button.setAttribute("aria-expanded", "false");
		current = null;
		if (back) {
			ui.button.focus();
		}
	}

	/* the day that is the tab stop of the grid: the one asked for, else the chosen one, else the first free one */
	function tabStop(days, year, month, wanted, chosen) {
		var prefix = monthKey(year, month) + "-";
		var first = Object.keys(days)
			.filter(function (key) {
				return key.indexOf(prefix) === 0;
			})
			.sort()[0];
		return [wanted, chosen].filter(function (key) {
			return key && key.indexOf(prefix) === 0;
		})[0] || first || prefix + "01";
	}

	function navButton(delta, label, glyph, off) {
		var control = el("button", {
			type: "button",
			class: "fb-nav",
			"data-fb-nav": String(delta),
			"aria-label": label || "",
		});
		control.appendChild(el("span", { "aria-hidden": "true" }, glyph));
		control.disabled = off;
		return control;
	}

	function render() {
		var side = current.side;
		var ui = sides[side];
		var days = current.days;
		var range = limits(side);
		var index = current.year * 12 + current.month;
		var chosen = state[side] ? dayKey(state[side], display) : "";
		var begin = side === "end" && state.start ? dayKey(state.start, display) : "";
		var stop = tabStop(days, current.year, current.month, current.focus, chosen);
		var title = el("h3", { class: "fb-month", id: "fb-" + side + "-month" }, monthTitle(current.year, current.month, cfg.lang));
		var head = el("div", { class: "fb-cal-head" });
		head.appendChild(navButton(-1, words.prev, "\u2039", index <= range.min));
		head.appendChild(title);
		head.appendChild(navButton(1, words.next, "\u203a", index >= range.max));
		var table = el("table", { class: "fb-grid", role: "grid", "aria-labelledby": title.id });
		var names = el("tr");
		weekdayNames(cfg.lang).forEach(function (name) {
			names.appendChild(el("th", { scope: "col" }, name));
		});
		table.appendChild(el("thead")).appendChild(names);
		var body = table.appendChild(el("tbody"));
		monthGrid(current.year, current.month).forEach(function (week) {
			var line = body.appendChild(el("tr"));
			week.forEach(function (key) {
				var cell = line.appendChild(el("td", { role: "gridcell" }));
				if (!key) {
					return;
				}
				var free = !!(days[key] && days[key].length);
				var classes = "fb-day" + (key === chosen ? " is-selected" : "") + (key === begin ? " is-start" : "");
				if (begin && chosen && key > begin && key < chosen) {
					classes += " is-between";
				}
				var day = el("button", {
					type: "button",
					class: classes,
					"data-fb-day": key,
					tabindex: key === stop ? "0" : "-1",
					"aria-label": fill(free ? words.free : words.busy, formatDay(key, cfg.lang)),
				});
				day.textContent = String(parseInt(key.slice(8), 10));
				if (!free) {
					day.setAttribute("aria-disabled", "true");
				}
				if (key === chosen) {
					cell.setAttribute("aria-selected", "true");
				}
				cell.appendChild(day);
			});
		});
		ui.pop.textContent = "";
		ui.pop.appendChild(head);
		ui.pop.appendChild(table);
		ui.pop.appendChild(el("button", { type: "button", class: "fb-link fb-pop-close", "data-fb-close": "" }, words.close || ""));
		ui.pop.setAttribute("aria-busy", "false");
		live.textContent = title.textContent;
		var target = null;
		if (current.focus.indexOf("nav:") === 0) {
			target = ui.pop.querySelector('[data-fb-nav="' + current.focus.slice(4) + '"]:not([disabled])');
		} else if (current.focus && current.focus !== "*") {
			target = ui.pop.querySelector('[data-fb-day="' + current.focus + '"]');
		}
		target = target || (current.focus ? ui.pop.querySelector("[tabindex='0']") : null);
		if (target) {
			target.focus();
		}
		current.focus = "";
	}

	/* show a month in the open calendar; `focus` is a day, "*" (the tab stop) or "nav:-1" / "nav:1" (a month button);
	   `advance` months may be skipped when the month has no free day */
	function showMonth(year, month, focus, advance) {
		var here = current;
		var number = ++here.pending;
		sides[here.side].pop.setAttribute("aria-busy", "true");
		monthDays(here.side, year, month)
			.then(function (days) {
				if (current !== here || number !== here.pending) {
					return;
				}
				if (advance > 0 && !Object.keys(days).length && year * 12 + month < limits(here.side).max) {
					var next = shiftMonth(year, month, 1);
					showMonth(next.year, next.month, focus, advance - 1);
					return;
				}
				here.year = year;
				here.month = month;
				here.days = days;
				here.focus = focus;
				render();
			})
			.catch(function () {
				if (current === here) {
					broke();
					closePop(true);
				}
			});
	}

	function openPop(side) {
		var again = current && current.side === side;
		closePop();
		if (again) {
			return;
		}
		var ui = sides[side];
		var at = parts(state[side] || (side === "end" ? state.start : Date.now()), display);
		current = { side: side, year: at.year, month: at.month, days: {}, focus: "", pending: 0 };
		ui.button.setAttribute("aria-expanded", "true");
		ui.pop.hidden = false;
		showMonth(at.year, at.month, "*", 3);
	}

	function choose(key) {
		var side = current.side;
		var list = current.days[key];
		if (!list || !list.length) {
			return;
		}
		var wanted = state[side] || (side === "end" ? state.start : null);
		var same = wanted && timeKey(wanted, display);
		var ms = list.filter(function (item) {
			return timeKey(item, display) === same;
		})[0];
		closePop();
		pick(side, ms || list[0]).then(function () {
			sides[side].select.focus();
		});
	}

	function onPopKey(event) {
		if (!current) {
			return;
		}
		if (event.key === "Escape") {
			event.preventDefault();
			closePop(true);
			return;
		}
		var key = event.target.getAttribute("data-fb-day");
		var next = key && moveFrom(key, event.key, event.shiftKey);
		if (!next) {
			return;
		}
		event.preventDefault();
		var at = next.split("-");
		var range = limits(current.side);
		var index = +at[0] * 12 + +at[1];
		if (index < range.min || index > range.max) {
			return;
		}
		if (+at[0] === current.year && +at[1] === current.month) {
			var cell = sides[current.side].pop.querySelector('[data-fb-day="' + next + '"]');
			event.target.setAttribute("tabindex", "-1");
			cell.setAttribute("tabindex", "0");
			cell.focus();
			return;
		}
		showMonth(+at[0], +at[1], next, 0);
	}

	function onPopClick(event) {
		var target = event.target.closest("button");
		if (!target || !current) {
			return;
		}
		if (target.hasAttribute("data-fb-close")) {
			closePop(true);
		} else if (target.hasAttribute("data-fb-nav")) {
			var delta = parseInt(target.getAttribute("data-fb-nav"), 10);
			var next = shiftMonth(current.year, current.month, delta);
			showMonth(next.year, next.month, "nav:" + delta, 0);
		} else if (target.hasAttribute("data-fb-day") && target.getAttribute("aria-disabled") !== "true") {
			choose(target.getAttribute("data-fb-day"));
		}
	}

	["start", "end"].forEach(function (side) {
		var ui = sides[side];
		ui.button.addEventListener("click", function () {
			openPop(side);
		});
		ui.pop.addEventListener("keydown", onPopKey);
		ui.pop.addEventListener("click", onPopClick);
		ui.box.addEventListener("focusout", function (event) {
			if (current && current.side === side && event.relatedTarget && !ui.box.contains(event.relatedTarget)) {
				closePop();
			}
		});
		ui.select.addEventListener("change", function () {
			if (ui.select.value) {
				pick(side, parseInt(ui.select.value, 10));
			}
		});
	});

	document.addEventListener("pointerdown", function (event) {
		if (current && !sides[current.side].box.contains(event.target)) {
			closePop();
		}
	});

	/* --- the zone of the display: a thin line, only when the visitor's zone shows another clock --- */

	var zoneBox = root.querySelector("[data-fb-zone]");
	if (zoneBox && browser && !sameClock(cfg.zone, browser, Date.now())) {
		var note = el("button", {
			type: "button",
			class: "fb-link fb-zone-btn",
			"aria-expanded": "false",
			"aria-controls": "fb-zone-choice",
		});
		var choice = el("fieldset", { class: "fb-zone-choice", id: "fb-zone-choice", hidden: "" });
		choice.appendChild(el("legend", { class: "fb-sr" }, words.zone_show));
		[
			[cfg.zone, words.zone_business, words.zone_note],
			[browser, words.zone_mine, words.zone_mine],
		].forEach(function (item, position) {
			var label = el("label", { class: "fb-radio" });
			var input = el("input", { type: "radio", name: "fb_zone", value: String(position) });
			input.checked = position === 0;
			input.addEventListener("change", function () {
				display = item[0];
				note.textContent = item[2];
				choice.hidden = true;
				note.setAttribute("aria-expanded", "false");
				var shown = current && current.side;
				closePop();
				if (shown) {
					openPop(shown);
				}
				syncAll();
			});
			label.appendChild(input);
			label.appendChild(el("span", {}, item[1]));
			choice.appendChild(label);
		});
		note.textContent = words.zone_note;
		note.addEventListener("click", function () {
			choice.hidden = !choice.hidden;
			note.setAttribute("aria-expanded", String(!choice.hidden));
		});
		zoneBox.appendChild(note);
		zoneBox.appendChild(choice);
		zoneBox.hidden = false;
	}

	/* --- the quote and the cart --- */

	/* the fields of the period, and the language of the page: the server answers (the quote rows, the language of the
	   booker's mails) in the page language, not in the one of the signed-in user's profile */
	function values() {
		var out = { item_code: cfg.item, _lang: cfg.lang };
		NAMES.forEach(function (name) {
			out[name] = root.elements[name].value;
		});
		return out;
	}

	function complete(args) {
		return NAMES.every(function (name) {
			return !!args[name];
		});
	}

	function refresh() {
		var args = values();
		fail("");
		var number = ++asked; /* the answer of an earlier period is dropped, also when this period is not complete */
		if (!complete(args)) {
			quote.textContent = "";
			return;
		}
		post("foss_booking.shop.quote", args)
			.then(function (answer) {
				if (number !== asked) {
					return; /* a newer period was asked meanwhile */
				}
				if (answer.ok && answer.body.message) {
					lines(quote, answer.body.message.lines || []);
				} else {
					quote.textContent = "";
					fail(message(answer.body));
				}
			})
			.catch(function () {
				if (number === asked) {
					quote.textContent = "";
					broke(); /* the request itself failed (network): say so instead of showing nothing */
				}
			});
	}

	function schedule() {
		clearTimeout(timer);
		timer = setTimeout(refresh, 250);
	}

	root.addEventListener("submit", function (event) {
		event.preventDefault();
		var args = values();
		if (!complete(args)) {
			fail(words.choose);
			return;
		}
		if (user() === "Guest") {
			var query = NAMES.map(function (name) {
				return name + "=" + encodeURIComponent(args[name]);
			}).join("&");
			window.location.href = "/login?redirect-to=" + encodeURIComponent(window.location.pathname + "?" + query);
			return;
		}
		button.disabled = true;
		fail("");
		post("foss_booking.shop.add_to_cart", args).then(function (answer) {
			if (answer.ok) {
				window.location.href = "/cart";
				return;
			}
			button.disabled = false;
			fail(message(answer.body));
		});
	});

	/* back from the login: the period chosen before (the wall clock of the business zone, as it was sent) */
	function matching(list, date, time) {
		return list.filter(function (ms) {
			return dayKey(ms, cfg.zone) === date && timeKey(ms, cfg.zone) === time;
		})[0];
	}

	function restore() {
		var query = new URLSearchParams(window.location.search);
		var args = {};
		NAMES.forEach(function (name) {
			args[name] = query.get(name) || "";
		});
		if (!complete(args)) {
			return Promise.resolve();
		}
		return request("start", args.start_date.slice(0, 7))
			.then(function (starts) {
				state.start = matching(starts, args.start_date, args.start_time);
				if (!state.start) {
					throw new Error("gone");
				}
				return request("end", args.end_date.slice(0, 7));
			})
			.then(function (ends) {
				state.end = matching(ends, args.end_date, args.end_time);
				if (!state.end) {
					throw new Error("gone");
				}
			})
			.catch(function () {
				state.start = state.end = null;
				fail(words.gone);
			})
			.then(function () {
				setFields();
				return syncAll();
			});
	}

	syncAll().then(restore);
})();
