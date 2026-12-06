/* Online Booking: the rental period picker on the Webshop page of a rental product (`shop.py`, `shop_logic.picker_html`).
   A complete period asks `foss_booking.shop.quote` and writes its lines into [data-fb-quote] as text; the button puts the
   period into the cart (`foss_booking.shop.add_to_cart`) and opens the cart. A guest is sent to the login and comes back
   to this page with the period filled in (the shop cart needs a customer account). */
(function () {
	"use strict";
	var root = document.querySelector("[data-fb-rental-picker]");
	if (!root) {
		return;
	}
	var NAMES = ["start_date", "start_time", "end_date", "end_time"];
	var quote = root.querySelector("[data-fb-quote]");
	var error = root.querySelector("[data-fb-error]");
	var button = root.querySelector("[data-fb-add]");
	var timer = null;
	var asked = 0;

	function values() {
		var out = { item_code: root.getAttribute("data-item-code") };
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

	function refresh() {
		var args = values();
		fail("");
		if (!complete(args)) {
			quote.textContent = "";
			return;
		}
		var number = ++asked;
		post("foss_booking.shop.quote", args).then(function (answer) {
			if (number !== asked) {
				return; /* a newer period was asked meanwhile */
			}
			if (answer.ok && answer.body.message) {
				lines(quote, answer.body.message.lines || []);
			} else {
				quote.textContent = "";
				fail(message(answer.body));
			}
		});
	}

	NAMES.forEach(function (name) {
		root.elements[name].addEventListener("change", function () {
			clearTimeout(timer);
			timer = setTimeout(refresh, 250);
		});
	});

	root.addEventListener("submit", function (event) {
		event.preventDefault();
		var args = values();
		if (user() === "Guest") {
			var query = NAMES.filter(function (name) {
				return args[name];
			})
				.map(function (name) {
					return name + "=" + encodeURIComponent(args[name]);
				})
				.join("&");
			var back = window.location.pathname + (query ? "?" + query : "");
			window.location.href = "/login?redirect-to=" + encodeURIComponent(back);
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

	/* back from the login: the period chosen before */
	var query = new URLSearchParams(window.location.search);
	NAMES.forEach(function (name) {
		if (query.get(name)) {
			root.elements[name].value = query.get(name);
		}
	});
	if (complete(values())) {
		refresh();
	}
})();
