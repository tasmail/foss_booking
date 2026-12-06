/* Online Booking: the script of the public pages. Plain JavaScript, no library, no external request.
   The pages work without it; it adds the picker without a reload, the time zone of the visitor, the form without a
   page change, messages next to the fields, the link fragment (id and token never go to the server in a URL) and the
   height message of the embed. The page sits on the site shell: the script works on the markup inside the root element
   `[data-fb-root]` (plus the `fb-js` class of the html element) and leaves the rest of the page alone. */
(function () {
	"use strict";
	var root = document.documentElement;
	root.classList.add("fb-js");

	var shell = document.querySelector("[data-fb-root]");
	if (!shell) {
		return;
	}
	var T = {};
	try {
		T = JSON.parse(shell.querySelector("#fb-i18n").textContent);
	} catch (error) {
		T = {};
	}
	var api = shell.getAttribute("data-fb-api") || "";
	var embedded = shell.classList.contains("fb-embed");

	/* the session token of the site: a signed-in visitor (and any visitor once the site gave the session one) is
	   refused without it, by the JSON endpoints (header) and by a form POST (field) alike */
	function csrfToken() {
		var token = window.frappe && window.frappe.csrf_token;
		return token && token !== "None" ? token : "";
	}

	function headers() {
		var values = { Accept: "application/json" };
		if (csrfToken()) {
			values["X-Frappe-CSRF-Token"] = csrfToken();
		}
		return values;
	}

	function csrfFields() {
		if (!csrfToken()) {
			return;
		}
		Array.prototype.forEach.call(shell.querySelectorAll('form[method="post"]'), function (form) {
			if (!form.querySelector("input[name=csrf_token]")) {
				var field = document.createElement("input");
				field.type = "hidden";
				field.name = "csrf_token";
				field.value = csrfToken();
				form.appendChild(field);
			}
		});
	}

	function say(text) {
		var region = shell.querySelector("#fb-status");
		if (region) {
			region.textContent = text || "";
		}
	}

	function query(values) {
		var pairs = [];
		Object.keys(values).forEach(function (key) {
			if (values[key]) {
				pairs.push(encodeURIComponent(key) + "=" + encodeURIComponent(values[key]));
			}
		});
		return pairs.join("&");
	}

	/* --- links with a fragment: #id=..&t=..&do=.. ---------------------------------------------------------------- */

	function takeFragment() {
		var data = {};
		var raw = window.location.hash.replace(/^#/, "");
		if (!raw) {
			return data;
		}
		raw.split("&").forEach(function (pair) {
			var parts = pair.split("=");
			if (parts[0]) {
				try {
					data[parts[0]] = decodeURIComponent(parts.slice(1).join("="));
				} catch (error) {
					data[parts[0]] = "";
				}
			}
		});
		// the token leaves the address bar and the history at once
		if (window.history && window.history.replaceState) {
			window.history.replaceState(null, "", window.location.pathname + window.location.search);
		}
		return data;
	}

	function tokenForms() {
		var form = shell.querySelector("[data-fb-token-form]");
		if (!form) {
			return;
		}
		var data = takeFragment();
		if (!data.id) {
			return;
		}
		var number = shell.querySelector("[data-fb-newlink-id]");
		if (number && !number.value) {
			number.value = data.id;
		}
		if (!data.t) {
			return;
		}
		form.querySelector("[data-fb-id]").value = data.id;
		form.querySelector("[data-fb-token]").value = data.t;
		form.querySelector("[data-fb-do]").value = data.do || "";
		form.hidden = false;
		Array.prototype.forEach.call(shell.querySelectorAll("[data-fb-nolink]"), function (node) {
			node.hidden = true;
		});
		if (form.hasAttribute("data-fb-auto")) {
			form.submit();
		}
	}

	/* --- the picker ------------------------------------------------------------------------------------------------ */

	function picker() {
		return shell.querySelector("[data-fb-picker]");
	}

	function currentParams(extra) {
		var box = picker();
		var filter = shell.querySelector("[data-fb-filter]");
		var values = {
			slug: box.getAttribute("data-slug"),
			lang: box.getAttribute("data-lang"),
			resource: box.getAttribute("data-resource"),
			tz: box.getAttribute("data-tz"),
			form: box.getAttribute("data-form")
		};
		if (filter) {
			var resource = filter.querySelector("[name=resource]");
			var zone = filter.querySelector("[name=tz]");
			values.resource = resource ? resource.value : values.resource;
			values.tz = zone ? zone.value : values.tz;
		}
		Object.keys(extra || {}).forEach(function (key) {
			values[key] = extra[key];
		});
		return values;
	}

	/* one tab stop in the calendar (the selected day, else the first); the arrow keys move inside it */
	function roving(active) {
		var days = Array.prototype.slice.call(shell.querySelectorAll(".fb-day[data-fb-day]"));
		if (!days.length) {
			return;
		}
		var keep = active || shell.querySelector(".fb-day.is-selected") || days[0];
		days.forEach(function (link) {
			link.setAttribute("tabindex", link === keep ? "0" : "-1");
		});
	}

	function swapPicker(html, focus) {
		var box = picker();
		var holder = document.createElement("div");
		holder.innerHTML = html;
		var fresh = holder.firstElementChild;
		box.parentNode.replaceChild(fresh, box);
		csrfFields();
		var zone = shell.querySelector("[data-fb-tz-field]");
		if (zone) {
			zone.value = fresh.getAttribute("data-tz");
		}
		var select = shell.querySelector("[data-fb-tz]");
		if (select) {  // the select follows the name the server settled on (a renamed zone, or one not in the short list)
			var wanted = fresh.getAttribute("data-tz");
			var have = Array.prototype.filter.call(select.options, function (option) {
				return option.value === wanted;
			})[0];
			if (!have) {
				have = document.createElement("option");
				have.value = wanted;
				have.textContent = fresh.getAttribute("data-zone-label") || wanted;
				select.insertBefore(have, select.firstChild);
			}
			if (have.hasAttribute("data-js") && fresh.getAttribute("data-zone-label")) {
				have.textContent = fresh.getAttribute("data-zone-label");  // "Bangkok, UTC+7", not the raw name
			}
			select.value = wanted;
			Array.prototype.forEach.call(select.querySelectorAll("option[data-js]"), function (option) {
				if (option.value !== wanted) {
					option.parentNode.removeChild(option);
				}
			});
		}
		var wrap = shell.querySelector("[data-fb-book-wrap]");
		if (wrap) {
			wrap.hidden = !fresh.querySelector(".fb-slot");
		}
		roving();
		var target = null;
		if (focus === "month") {
			target = fresh.querySelector(".fb-month");
		} else if (focus === "slots") {
			target = fresh.querySelector(".fb-slots legend");
		}
		if (target) {
			target.setAttribute("tabindex", "-1");
			target.focus();
		}
	}

	function loadPicker(extra, focus) {
		var box = picker();
		if (!box) {
			return Promise.resolve();
		}
		say(T.loading);
		box.setAttribute("aria-busy", "true");
		return window
			.fetch(api + "slots?" + query(currentParams(extra)), { credentials: "same-origin", headers: headers() })
			.then(function (response) {
				return response.json().then(function (data) {
					return { ok: response.ok, data: data.message || data };
				});
			})
			.then(function (result) {
				box.removeAttribute("aria-busy");
				say("");
				if (result.ok && result.data.html) {
					swapPicker(result.data.html, focus);
				} else {
					say(T.error);
				}
			})
			.catch(function () {
				box.removeAttribute("aria-busy");
				say(T.network);
			});
	}

	document.addEventListener("click", function (event) {
		var link = event.target.closest && event.target.closest("a[data-fb-month], a[data-fb-day], button[data-fb-month], button[data-fb-day]");
		if (!link || !picker() || event.metaKey || event.ctrlKey || event.shiftKey || event.button) {
			return;
		}
		event.preventDefault();
		if (link.hasAttribute("data-fb-month") && link.hasAttribute("data-fb-day")) {
			loadPicker({ month: link.getAttribute("data-fb-month"), day: link.getAttribute("data-fb-day") }, "slots");
		} else if (link.hasAttribute("data-fb-day")) {
			loadPicker({ month: picker().getAttribute("data-month"), day: link.getAttribute("data-fb-day") }, "slots");
		} else {
			loadPicker({ month: link.getAttribute("data-fb-month"), day: "" }, "month");
		}
	});

	document.addEventListener("change", function (event) {
		if (event.target.hasAttribute && event.target.hasAttribute("data-fb-refresh") && picker()) {
			loadPicker({ month: "", day: "" }, "month");
		}
	});

	/* the arrow keys move between the days that have free times; Page Up and Page Down change the month */
	document.addEventListener("keydown", function (event) {
		var day = event.target.closest && event.target.closest(".fb-day[data-fb-day]");
		if (!day) {
			return;
		}
		if (event.key === "PageUp" || event.key === "PageDown") {
			var month = shell.querySelector('.fb-nav[data-fb-dir="' + (event.key === "PageUp" ? "prev" : "next") + '"]');
			if (month) {
				event.preventDefault();
				month.click();
			}
			return;
		}
		var steps = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
		var cells = Array.prototype.slice.call(shell.querySelectorAll(".fb-grid td"));
		var here = cells.indexOf(day.parentNode);
		var found = null;
		if (event.key in steps) {
			for (var index = here + steps[event.key]; index >= 0 && index < cells.length; index += steps[event.key]) {
				found = cells[index].querySelector("[data-fb-day]");
				if (found) {
					break;
				}
			}
		} else if (event.key === "Home" || event.key === "End") {
			var days = Array.prototype.slice.call(shell.querySelectorAll(".fb-day[data-fb-day]"));
			found = event.key === "Home" ? days[0] : days[days.length - 1];
		} else {
			return;
		}
		event.preventDefault();
		if (found) {
			roving(found);
			found.focus();
		}
	});

	function detectZone() {
		var select = shell.querySelector("[data-fb-tz]");
		if (!select || /(^|&|\?)tz=/.test(window.location.search)) {
			return;
		}
		var zone = "";
		try {
			zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
		} catch (error) {
			zone = "";
		}
		if (!/^[A-Za-z0-9_+\/-]{1,64}$/.test(zone) || select.value === zone) {
			return;
		}
		var known = Array.prototype.some.call(select.options, function (option) {
			return option.value === zone;
		});
		if (!known) {
			var option = document.createElement("option");
			option.value = zone;
			option.setAttribute("data-js", "1");
			option.textContent = zone.replace(/_/g, " ");
			select.insertBefore(option, select.firstChild);
		}
		select.value = zone;
		loadPicker({ tz: zone, month: "", day: "" }, "");
	}

	/* The note "Time in Kyiv" of the rental page shows only when the clock of the visitor's browser differs from the clock
	   of the business zone; without the script it stays shown (the stylesheet hides it only when this script runs). */
	function sameClock(first, second) {
		var shown = { hour12: false, year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric" };
		try {
			var one = new Intl.DateTimeFormat("en-GB", Object.assign({ timeZone: first }, shown));
			var two = new Intl.DateTimeFormat("en-GB", Object.assign({ timeZone: second }, shown));
			for (var day = 0; day < 400; day += 30) {  // a clock change of one zone only shows up within the year
				var moment = new Date(Date.now() + day * 86400000);
				if (one.format(moment) !== two.format(moment)) {
					return false;
				}
			}
		} catch (error) {
			return true;  // a zone this browser does not know: no note
		}
		return true;
	}

	function zoneNotes() {
		var mine = "";
		try {
			mine = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
		} catch (error) {
			mine = "";
		}
		Array.prototype.forEach.call(shell.querySelectorAll("[data-fb-zone-note]"), function (note) {
			var business = note.getAttribute("data-fb-zone-note");
			if (mine && business && !sameClock(mine, business)) {
				note.classList.add("is-different");
			}
		});
	}

	/* --- the booking form -------------------------------------------------------------------------------------------- */

	function bookForm() {
		var form = shell.querySelector("[data-fb-book]");
		if (!form) {
			return;
		}
		var errorBox = form.querySelector("[data-fb-error]");
		var button = form.querySelector("[data-fb-submit]");

		function clearErrors() {
			errorBox.hidden = true;
			errorBox.textContent = "";
			Array.prototype.forEach.call(shell.querySelectorAll(".fb-err[data-js]"), function (node) {
				node.parentNode.removeChild(node);
			});
			Array.prototype.forEach.call(form.querySelectorAll("[aria-invalid]"), function (node) {
				node.removeAttribute("aria-invalid");
				node.removeAttribute("aria-describedby");
			});
		}

		/* a message next to the field, tied to it with aria-describedby */
		function mark(field, text) {
			var id = "fb-err-" + (field.name || "x").replace(/[^a-z0-9_-]/gi, "");
			var note = document.createElement("p");
			note.className = "fb-err";
			note.id = id;
			note.setAttribute("data-js", "1");
			note.textContent = text;
			var holder = field.closest(".fb-field") || field.parentNode;
			holder.appendChild(note);
			field.setAttribute("aria-invalid", "true");
			field.setAttribute("aria-describedby", id);
		}

		function validate() {
			var first = null;
			var fields = form.querySelectorAll("input[required], select[required], textarea[required]");
			Array.prototype.forEach.call(fields, function (field) {
				var bad = "";
				if (field.type === "checkbox") {
					bad = field.checked ? "" : field.name === "consent" ? T.v_consent : T.v_required;
				} else if (!field.value.trim()) {
					bad = T.v_required;
				} else if (field.type === "email" && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(field.value.trim())) {
					bad = T.v_email;
				}
				if (bad) {
					mark(field, bad);
					first = first || field;
				}
			});
			if (!shell.querySelector("input[name=start]:checked")) {
				var slots = shell.querySelector("[data-fb-slots-live]");
				if (slots) {
					var note = document.createElement("p");
					note.className = "fb-err";
					note.setAttribute("data-js", "1");
					note.id = "fb-err-start";
					note.textContent = T.v_slot;
					slots.appendChild(note);
					var radio = shell.querySelector("input[name=start]");
					if (radio) {
						radio.setAttribute("aria-describedby", "fb-err-start");
						radio.setAttribute("aria-invalid", "true");
						first = first || radio;
					}
				}
			}
			return first;
		}

		function fail(text, field) {
			button.disabled = false;
			button.textContent = T.book || button.textContent;
			var target = field ? form.elements[field] : null;
			if (target && target.nodeType === 1 && target.type !== "hidden") {
				mark(target, text);
				target.focus();
				return;
			}
			errorBox.textContent = text;
			errorBox.hidden = false;
			errorBox.setAttribute("tabindex", "-1");
			errorBox.focus();
		}

		form.addEventListener("submit", function (event) {
			if (!window.FormData || !window.fetch) {
				return;
			}
			clearErrors();
			event.preventDefault();
			var first = validate();
			if (first) {
				first.focus();
				return;
			}
			var data = new window.FormData(form);
			if (embedded) {
				data.set("embed", "1");
			}
			button.disabled = true;
			button.textContent = T.sending || "";
			window
				.fetch(api + "book", { method: "POST", body: new window.URLSearchParams(data), credentials: "same-origin", headers: headers() })
				.then(function (response) {
					return response.json().then(function (data2) {
						return { ok: response.ok, status: response.status, data: data2.message || data2 };
					});
				})
				.then(function (result) {
					if (result.ok && result.data.html) {
						var flow = shell.querySelector("[data-fb-flow]");
						flow.innerHTML = result.data.html;
						csrfFields();
						var shown = flow.querySelector("[data-fb-result]");
						if (shown) {
							shown.focus();
						}
						window.scrollTo(0, 0);
						return;
					}
					var info = result.data || {};
					if (info.ts && form.elements.ts) {
						form.elements.ts.value = info.ts;  // a fresh stamp: the form can be sent again at once
					}
					if (info.html && picker()) {
						swapPicker(info.html, "slots");
					}
					fail(info.error || T.error, info.field && info.field !== "start" ? info.field : "");
				})
				.catch(function () {
					fail(T.network, "");
				});
		});
	}

	/* --- a rental: the interval fields are copied into the details form and the quote is asked for ------------------ */

	function rentalForm() {
		var root = shell.querySelector("[data-fb-rental]");
		if (!root || !window.fetch) {
			return;
		}
		T.book = T.send_request || T.book;
		var fields = root.querySelectorAll("[data-fb-rental-field]");
		var box = root.querySelector("[data-fb-quote]");
		var timer = null;
		var latest = 0;  // a slower, older answer never overwrites a newer one
		var several = !!root.getAttribute("data-fb-choose");

		function copy() {
			Array.prototype.forEach.call(fields, function (field) {
				var target = root.querySelector('[data-fb-copy="' + field.name + '"]');
				if (target) {
					target.value = field.value;
				}
			});
		}

		function show(lines, free, error) {
			box.textContent = "";
			(lines || []).forEach(function (text) {
				var line = document.createElement("p");
				line.textContent = text;
				box.appendChild(line);
			});
			var note = document.createElement("p");
			if (error) {
				note.className = "fb-err";
				note.textContent = error;
			} else if (free === true) {
				note.className = "fb-ok";
				note.textContent = (several ? T.rental_free_any : T.rental_free) || "";
			} else if (free === false) {
				note.className = "fb-err";
				note.textContent = (several ? T.rental_busy_any : T.rental_busy) || "";
			}
			if (note.textContent) {
				box.appendChild(note);
			}
		}

		function ask() {
			copy();
			var values = {};
			var complete = true;
			Array.prototype.forEach.call(fields, function (field) {
				values[field.name] = field.value;
				complete = complete && !!field.value;
			});
			if (!complete) {
				latest++;  // an answer still on its way is for an interval that is gone
				return;
			}
			var mine = ++latest;
			values.slug = root.getAttribute("data-fb-slug");
			values.lang = root.getAttribute("data-fb-lang");
			window
				.fetch(api + "rental_quote?" + query(values), { credentials: "same-origin", headers: headers() })
				.then(function (response) {
					return response.json().then(function (data) {
						return data.message || data;
					});
				})
				.then(function (data) {
					if (mine === latest) {
						show(data.lines, data.free, data.ok ? "" : data.error);
					}
				})
				.catch(function () {
					if (mine === latest) {
						show([], null, T.network);
					}
				});
		}

		Array.prototype.forEach.call(fields, function (field) {
			field.addEventListener("change", function () {
				copy();
				window.clearTimeout(timer);
				timer = window.setTimeout(ask, 400);
			});
		});
		copy();
	}

	/* --- the height of the embed ----------------------------------------------------------------------------------- */

	function reportHeight() {
		if (!embedded || window.parent === window) {
			return;
		}
		var origins = (shell.getAttribute("data-fb-origins") || "").split(" ").filter(Boolean);
		var last = 0;
		function send() {
			var height = Math.ceil(document.documentElement.getBoundingClientRect().height);
			if (height === last) {
				return;
			}
			last = height;
			origins.forEach(function (origin) {
				window.parent.postMessage({ type: "foss_booking:height", height: height }, origin);
			});
		}
		send();
		if (window.ResizeObserver) {
			new window.ResizeObserver(send).observe(document.documentElement);
		}
		window.addEventListener("load", send);
	}

	document.addEventListener("click", function (event) {
		if (event.target.closest && event.target.closest("[data-fb-print]")) {
			window.print();
		}
	});

	csrfFields();
	tokenForms();
	roving();
	detectZone();
	zoneNotes();
	bookForm();
	rentalForm();
	reportHeight();
})();
