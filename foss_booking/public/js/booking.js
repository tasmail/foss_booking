/* Online Booking: the script of the public pages. Plain JavaScript, no library, no external request.
   The pages work without it; it adds the picker without a reload, the time zone of the visitor, the form without a
   page change, the link fragment (id and token never go to the server in a URL) and the height message of the embed. */
(function () {
	"use strict";
	var root = document.documentElement;
	root.classList.add("fb-js");

	var T = {};
	try {
		T = JSON.parse(document.getElementById("fb-i18n").textContent);
	} catch (error) {
		T = {};
	}
	var body = document.body;
	var api = body.getAttribute("data-fb-api") || "";
	var embedded = body.classList.contains("fb-embed");

	function say(text) {
		var region = document.getElementById("fb-status");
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
		var form = document.querySelector("[data-fb-token-form]");
		if (!form) {
			return;
		}
		var data = takeFragment();
		if (!data.id) {
			return;
		}
		form.querySelector("[data-fb-id]").value = data.id;
		var token = form.querySelector("[data-fb-token]");
		if (token) {
			token.value = data.t || "";
		}
		var action = form.querySelector("[data-fb-do]");
		if (action) {
			action.value = data.do || "";
		}
		form.classList.add("has-fragment");
		if (form.hasAttribute("data-fb-auto") && data.t) {
			form.submit();
		}
	}

	/* --- the picker ------------------------------------------------------------------------------------------------ */

	function picker() {
		return document.querySelector("[data-fb-picker]");
	}

	function currentParams(extra) {
		var box = picker();
		var filter = document.querySelector("[data-fb-filter]");
		var values = {
			slug: box.getAttribute("data-slug"),
			lang: box.getAttribute("data-lang"),
			specialist: box.getAttribute("data-specialist"),
			tz: box.getAttribute("data-tz"),
			form: box.getAttribute("data-form")
		};
		if (filter) {
			var specialist = filter.querySelector("[name=specialist]");
			var zone = filter.querySelector("[name=tz]");
			values.specialist = specialist ? specialist.value : values.specialist;
			values.tz = zone ? zone.value : values.tz;
		}
		Object.keys(extra || {}).forEach(function (key) {
			values[key] = extra[key];
		});
		return values;
	}

	function swapPicker(html, focus) {
		var box = picker();
		var holder = document.createElement("div");
		holder.innerHTML = html;
		var fresh = holder.firstElementChild;
		box.parentNode.replaceChild(fresh, box);
		var zone = document.querySelector("[data-fb-tz-field]");
		if (zone) {
			zone.value = fresh.getAttribute("data-tz");
		}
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
			.fetch(api + "slots?" + query(currentParams(extra)), { credentials: "same-origin", headers: { Accept: "application/json" } })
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
		var link = event.target.closest && event.target.closest("a[data-fb-month], a[data-fb-day]");
		if (!link || !picker() || event.metaKey || event.ctrlKey || event.shiftKey || event.button) {
			return;
		}
		event.preventDefault();
		if (link.hasAttribute("data-fb-day")) {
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

	/* the arrow keys move between the days that have free times */
	document.addEventListener("keydown", function (event) {
		var day = event.target.closest && event.target.closest("a[data-fb-day]");
		var steps = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
		if (!day || !(event.key in steps)) {
			return;
		}
		var days = Array.prototype.slice.call(document.querySelectorAll("a[data-fb-day]"));
		var cells = Array.prototype.slice.call(document.querySelectorAll(".fb-grid td"));
		var here = cells.indexOf(day.parentNode);
		var step = steps[event.key];
		for (var index = here + step; index >= 0 && index < cells.length; index += step) {
			var link = cells[index].querySelector("a[data-fb-day]");
			if (link) {
				event.preventDefault();
				link.focus();
				return;
			}
		}
		if (days.length) {
			event.preventDefault();
		}
	});

	function detectZone() {
		var select = document.querySelector("[data-fb-tz]");
		if (!select || /(^|&|\?)tz=/.test(window.location.search)) {
			return;
		}
		var zone = "";
		try {
			zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
		} catch (error) {
			zone = "";
		}
		var known = Array.prototype.some.call(select.options, function (option) {
			return option.value === zone;
		});
		if (known && select.value !== zone) {
			select.value = zone;
			loadPicker({ tz: zone, month: "", day: "" }, "");
		}
	}

	/* --- the booking form -------------------------------------------------------------------------------------------- */

	function bookForm() {
		var form = document.querySelector("[data-fb-book]");
		if (!form) {
			return;
		}
		var errorBox = form.querySelector("[data-fb-error]");
		var button = form.querySelector("[data-fb-submit]");

		function fail(text) {
			errorBox.textContent = text;
			errorBox.hidden = false;
			button.disabled = false;
			button.textContent = T.book || button.textContent;
		}

		form.addEventListener("submit", function (event) {
			if (!window.FormData || !window.fetch) {
				return;
			}
			event.preventDefault();
			errorBox.hidden = true;
			var data = new window.FormData(form);
			if (embedded) {
				data.append("embed", "1");
			}
			var month = picker() && picker().getAttribute("data-month");
			if (month) {
				data.append("month", month);
			}
			button.disabled = true;
			button.textContent = T.sending || "";
			window
				.fetch(api + "book", { method: "POST", body: new window.URLSearchParams(data), credentials: "same-origin", headers: { Accept: "application/json" } })
				.then(function (response) {
					return response.json().then(function (data2) {
						return { ok: response.ok, status: response.status, data: data2.message || data2 };
					});
				})
				.then(function (result) {
					if (result.ok && result.data.html) {
						var flow = document.querySelector("[data-fb-flow]");
						flow.innerHTML = result.data.html;
						var shown = flow.querySelector("[data-fb-result]");
						if (shown) {
							shown.focus();
						}
						window.scrollTo(0, 0);
						return;
					}
					if (result.data && result.data.html && picker()) {
						swapPicker(result.data.html, "slots");
					}
					fail((result.data && result.data.error) || T.error);
				})
				.catch(function () {
					fail(T.network);
				});
		});
	}

	/* --- the height of the embed ----------------------------------------------------------------------------------- */

	function reportHeight() {
		if (!embedded || window.parent === window) {
			return;
		}
		var origins = (body.getAttribute("data-fb-origins") || "").split(" ").filter(Boolean);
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

	tokenForms();
	detectZone();
	bookForm();
	reportHeight();
})();
