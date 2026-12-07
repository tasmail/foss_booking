/* Online Booking: the Pay form of the order page (`templates/pages/order.html`). The form stays ERPNext's own POST (the
   gateway redirect after it is untouched); before it is sent the script asks the server again, with a plain GET of the
   same page, whether the order can still be paid from it. A tab that was left open while the order was paid (or while the
   session ended) would otherwise send a POST that ERPNext answers with its generic error page.
   - The page still draws the form: its fresh token replaces the one of the tab and the form is sent as it is.
   - The page draws no form: a short notice is shown and nothing is sent ("gone"); when the page is refused or is the login
     of the site the notice is the "refused" one.
   - The check itself fails (network, server error): the form is sent as it is, the page behaves as it did without the script.
   The notice texts come from the form (`data-fb-gone`, `data-fb-refused`) and are set as text. */
(function () {
	"use strict";

	var form = document.querySelector("form[data-fb-pay]");
	if (!form || !window.fetch || !window.DOMParser) {
		return;
	}
	var notice = form.querySelector("[data-fb-pay-notice]");
	var button = form.querySelector("button");
	var busy = false;

	function show(text) {
		notice.textContent = text;
		notice.hidden = false;
	}

	// "send", "gone" or "refused", and the fresh token of the page when it has the form
	function verdict(response) {
		if (response.status >= 500) {
			return Promise.resolve({ what: "send" });
		}
		var moved = response.redirected && new URL(response.url).pathname !== window.location.pathname;
		if (!response.ok || moved) {
			return Promise.resolve({ what: "refused" });
		}
		return response.text().then(function (text) {
			var fresh = new DOMParser().parseFromString(text, "text/html").querySelector("form[data-fb-pay] [name=csrf_token]");
			return fresh ? { what: "send", token: fresh.value } : { what: "gone" };
		});
	}

	form.addEventListener("submit", function (event) {
		event.preventDefault();
		if (busy) {
			return;
		}
		busy = true;
		button.disabled = true;
		notice.hidden = true;
		fetch(window.location.href, { credentials: "same-origin", cache: "no-store", headers: { Accept: "text/html" } })
			.then(verdict)
			.catch(function () {
				return { what: "send" };
			})
			.then(function (result) {
				busy = false;
				button.disabled = false;
				if (result.what === "send") {
					if (result.token) {
						form.elements.csrf_token.value = result.token;
					}
					form.submit(); // the native POST: the form's own submit event is not fired again
				} else {
					show(form.getAttribute("data-fb-" + result.what));
				}
			});
	});
})();
