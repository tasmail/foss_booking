/* The script of the Pay form (public/js/order_pay.js) in a DOM (jsdom, needs `JSDOM_PATH`) against a fake server: the page
   is the golden order page of the app (tests/golden/order/pay-on.html). Usage: node pay_test.js <page.html>. */
"use strict";
var assert = require("assert");
var fs = require("fs");
var path = require("path");
var JSDOM = require(process.env.JSDOM_PATH).JSDOM;
var source = fs.readFileSync(path.join(__dirname, "..", "..", "foss_booking", "public", "js", "order_pay.js"), "utf8");
var html = fs.readFileSync(process.argv[2], "utf8");
var ORDER = "https://shop.test/orders/SAL-ORD-1";

function reply(status, body, url, redirected) {
	return Promise.resolve({
		ok: status < 400,
		status: status,
		url: url || ORDER,
		redirected: !!redirected,
		text: function () {
			return Promise.resolve(body);
		},
	});
}

function pageWithToken(token) {
	return html.replace("csrf-of-the-session", token);
}

// the fake answers of the server to the check; every one is a function of the page of the tab
var cases = {
	"still payable: the fresh token is taken and the POST is sent": {
		answer: function () {
			return reply(200, pageWithToken("fresh-token"));
		},
		submitted: true,
		token: "fresh-token",
	},
	"paid meanwhile: the notice, no POST": {
		answer: function () {
			return reply(200, html.replace(/<form[\s\S]*<\/form>/, ""));
		},
		notice: "data-fb-gone",
	},
	"signed out, the login page after a redirect: the refused notice": {
		answer: function () {
			return reply(200, "<html>login</html>", "https://shop.test/login?redirect-to=/orders/SAL-ORD-1", true);
		},
		notice: "data-fb-refused",
	},
	"refused with 403: the refused notice": {
		answer: function () {
			return reply(403, "<html>Not Permitted</html>");
		},
		notice: "data-fb-refused",
	},
	"a redirect to the same page is not a refusal": {
		answer: function () {
			return reply(200, pageWithToken("fresh-token"), ORDER, true);
		},
		submitted: true,
		token: "fresh-token",
	},
	"the server fails (500): the POST is sent as it is": {
		answer: function () {
			return reply(500, "error");
		},
		submitted: true,
		token: "csrf-of-the-session",
	},
	"the network fails: the POST is sent as it is": {
		answer: function () {
			return Promise.reject(new TypeError("network"));
		},
		submitted: true,
		token: "csrf-of-the-session",
	},
};

function sleep() {
	return new Promise(function (resolve) {
		setTimeout(resolve, 5);
	});
}

async function run(name, spec) {
	var dom = new JSDOM(html, { url: ORDER + "#top", runScripts: "outside-only" });
	var window = dom.window;
	var form = window.document.querySelector("form[data-fb-pay]");
	var notice = form.querySelector("[data-fb-notice]");
	var button = form.querySelector("button");
	var calls = [];
	var submits = 0;
	form.setAttribute("data-fb-gone", "<b>gone</b> text");
	window.HTMLFormElement.prototype.submit = function () {
		submits++;
	};
	window.fetch = function (url, options) {
		calls.push({ url: url, options: options });
		return spec.answer();
	};
	window.eval(source);
	assert.strictEqual(notice.hidden, true, name);

	notice.hidden = false; // the notice of an earlier press
	var event = new window.Event("submit", { cancelable: true });
	form.dispatchEvent(event);
	assert.strictEqual(notice.hidden, true, name + ": a new press hides the earlier notice");
	assert.strictEqual(event.defaultPrevented, true, name + ": the native POST waits for the check");
	assert.strictEqual(button.disabled, true, name + ": the button is off while it checks");
	form.dispatchEvent(new window.Event("submit", { cancelable: true })); // a second press while it checks
	await sleep();

	assert.strictEqual(calls.length, 1, name + ": one check");
	assert.strictEqual(calls[0].url, ORDER + "#top");
	assert.strictEqual(calls[0].options.credentials, "same-origin");
	assert.strictEqual(calls[0].options.cache, "no-store", name + ": the check is never answered from the cache");
	assert.strictEqual(calls[0].options.method, undefined, name + ": the check is a GET");
	assert.strictEqual(button.disabled, false, name + ": the button is back");
	assert.strictEqual(submits, spec.submitted ? 1 : 0, name + ": POST sent or not");
	assert.strictEqual(form.elements.csrf_token.value, spec.token || "csrf-of-the-session", name);
	if (spec.notice) {
		assert.strictEqual(notice.hidden, false, name);
		assert.strictEqual(notice.textContent, form.getAttribute(spec.notice), name + ": the text of the form");
		assert.strictEqual(notice.children.length, 0, name + ": set as text, never as markup");
	} else {
		assert.strictEqual(notice.hidden, true, name);
	}
}

(async function () {
	for (var name of Object.keys(cases)) {
		await run(name, cases[name]);
	}
	// without the form (a page that has no Pay) the script does nothing
	var dom = new JSDOM("<p>no form</p>", { url: ORDER, runScripts: "outside-only" });
	dom.window.eval(source);
	console.log("ok");
})().catch(function (error) {
	console.error(error);
	process.exit(1);
});
