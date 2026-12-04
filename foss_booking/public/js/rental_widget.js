/* Online Booking: the rental request form on the Webshop page of a rental product. The server puts one marker
   ([data-foss-rental]) on that page only; this script exists only there. It hides "Add to Cart" / "View in Cart" and shows
   the public rental page (same site, in a frame) in its place: the same checks, quote, limits and result view. It
   reads the address from the marker, builds the frame with the DOM API and puts no text from data into the page as HTML.
   The selectors of the Webshop template are the contract of `tests/test_webshop_widget.py`. */
(function () {
	"use strict";
	var marker = document.querySelector("[data-foss-rental]");
	if (!marker) {
		return;
	}
	var address = marker.getAttribute("data-frame") || "";
	if (!/^\/[A-Za-z0-9_-]+\/embed\/[a-z0-9]+(-[a-z0-9]+)*\?lang=(uk|ru|en)$/.test(address)) {
		return;
	}
	var cart = document.querySelector(".item-cart[data-variant-item-code]");
	if (cart) {
		cart.querySelectorAll(".btn-add-to-cart, .btn-view-in-cart").forEach(function (button) {
			button.classList.add("foss-rental-gone");
		});
	}
	var link = marker.querySelector(".foss-rental-link");
	if (link) {
		link.hidden = true;
	}
	var wrap = document.createElement("div");
	wrap.className = "foss-rental-widget";
	var frame = document.createElement("iframe");
	frame.src = address;
	frame.title = marker.getAttribute("data-title") || "";
	frame.className = "foss-rental-frame";
	frame.setAttribute("scrolling", "no");
	wrap.appendChild(frame);
	var column = cart ? cart.querySelector(".col-md-12") : null;
	(column || marker).appendChild(wrap);

	function size() {
		var doc = frame.contentDocument;
		if (doc && doc.documentElement) {
			frame.style.height = Math.ceil(doc.documentElement.getBoundingClientRect().height) + "px";
		}
	}
	frame.addEventListener("load", function () {
		var doc = frame.contentDocument;
		if (doc && doc.head && !doc.getElementById("foss-rental-frame-style")) {
			/* a stylesheet of this site (the framed page does not allow an inline style) */
			var sheet = doc.createElement("link");
			sheet.id = "foss-rental-frame-style";
			sheet.rel = "stylesheet";
			sheet.href = "/assets/foss_booking/css/rental_frame.css";
			doc.head.appendChild(sheet);
		}
		size();
		if (doc && doc.documentElement && window.ResizeObserver) {
			new window.ResizeObserver(size).observe(doc.documentElement);
		}
	});
})();
