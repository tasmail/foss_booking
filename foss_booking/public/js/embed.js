/* Online Booking: the loader of the booking page on another site. It adds one frame and sizes it from the height the
   page reports; it reads only the message of its own frame, from the origin of the booking site.
   <script src="https://SITE/book/embed.js" data-slug="service" data-lang="uk" data-theme="light"></script>
   Without data-slug the frame shows the list of services (`/book/embed`). */
(function () {
	"use strict";
	var script = document.currentScript;
	if (!script || !script.src) {
		return;
	}
	var source = new URL(script.src, window.location.href);
	var base = source.origin + source.pathname.replace(/\/embed\.js$/, "");
	var slug = script.getAttribute("data-slug") || "";
	if (slug && !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(slug)) {
		return;
	}
	var lang = script.getAttribute("data-lang") || "";
	var theme = script.getAttribute("data-theme") || "";
	var words = {
		uk: ["Запис онлайн", "Відкрити сторінку запису"],
		ru: ["Онлайн-запись", "Открыть страницу записи"],
		en: ["Online booking", "Open the booking page"]
	};
	var text = words[lang] || words.en;
	var pairs = [];
	if (/^(uk|ru|en)$/.test(lang)) {
		pairs.push("lang=" + lang);
	}
	if (/^(light|dark)$/.test(theme)) {
		pairs.push("theme=" + theme);
	}
	var frame = document.createElement("iframe");
	frame.src = base + "/embed" + (slug ? "/" + slug : "") + (pairs.length ? "?" + pairs.join("&") : "");
	frame.title = script.getAttribute("data-title") || text[0];
	frame.setAttribute("loading", "lazy");
	frame.style.width = "100%";
	frame.style.border = "0";
	frame.style.minHeight = "480px";
	frame.style.colorScheme = "normal";
	var heard = false;

	window.addEventListener("message", function (event) {
		if (event.origin !== source.origin || event.source !== frame.contentWindow) {
			return;
		}
		var data = event.data;
		if (!data || data.type !== "foss_booking:height") {
			return;
		}
		var height = Number(data.height);
		if (isFinite(height) && height >= 100 && height <= 20000) {
			heard = true;
			frame.style.height = Math.ceil(height) + "px";
		}
	});

	script.parentNode.insertBefore(frame, script.nextSibling);

	/* A frame that never reports was refused (for example the site of the booking page, or a proxy in front of it,
	   sends X-Frame-Options: SAMEORIGIN) or this site is not in the list of allowed sites: offer the plain page. */
	window.setTimeout(function () {
		if (heard) {
			return;
		}
		var link = document.createElement("a");
		link.href = base + (slug ? "/" + slug : "") + (pairs.length ? "?" + pairs.join("&") : "");
		link.target = "_blank";
		link.rel = "noopener";
		link.textContent = text[1];
		frame.parentNode.insertBefore(link, frame.nextSibling);
		if (window.console && window.console.warn) {
			window.console.warn("foss_booking: the booking frame did not answer; it may be blocked by a frame header or by the list of allowed sites.");
		}
	}, 8000);
})();
