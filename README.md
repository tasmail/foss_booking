# Online Booking (foss_booking)

Online booking and rental for Frappe and ERPNext v15 and v16: customers book a time with a person or a machine on a page of your
site, or ask for a rental on the product page of your shop, and the business sees everything in the Desk. AGPL-3.0-or-later licence.

The booking pages are ordinary pages of the site: they take the header, footer, menu, colours and language switch of
the website (and of Website Kit when it is installed). The app has no look settings of its own (no brand colour, logo or
footer text). Mails and print forms use the standard ERPNext mechanisms (Email Template, Letter Head, Print Style).

## What it does

Names: a **Booking Offer** is what is offered (a service with its rules, or a rental of one Item); a **Booking Resource**
is who or what is booked (a person, or a machine). A **Booking** is one booked time.

### Appointments

For customers:
- a public booking page (default address `/book`) with the services, a month calendar and the free times in the
  visitor's own time zone, a booking form with the questions of the service, and a booking number;
- confirmation by e-mail link, reminders, and cancel or reschedule by a link in the mail, also without JavaScript (a
  one-time page that lists the bookings of an address); the confirmation and reschedule mails carry a calendar file
  (`.ics`), the cancellation mail a calendar file that removes the event;
- pages and mails in Ukrainian, Russian and English, usable on a phone and with a keyboard;
- an embed for another site (one script tag; with a service address it frames that service, without one the list of
  services). It is a standalone page for appointments only (a rental address answers the neutral 404), light only, and
  it works only for the sites listed under "Sites that may embed the booking page" in Booking Settings;
- the customer's right to download or delete their data.

For staff:
- offers (duration, buffers, minimum notice, price, questions, a picture), resources with a photo, working hours,
  holidays and time off, teams (the customer chooses, round robin, or all at once);
- on a Booking form a manager or the booking's own resource can reschedule it (the customer gets the usual reschedule
  mail); only a cancelled or completed booking can be deleted;
- a double booking is closed in the database, not only in the page.

### Rental

A rental is an Offer in Rental mode that belongs to exactly one non-stock Item. The customer picks a start and an end
(whole hours are billed, a minimum and a maximum apply, 31 days at most); the machine is held for the whole span and every
rental waits for the owner's approval.

A rental has no page on the booking site: it is not in the list or the embed, and its page address answers the neutral
404. It is requested only on the **Webshop product page** of its Item (Webshop must be installed):

1. The product page shows a period picker in place of "Add to Cart": two buttons (start and end) that open a month
   calendar and a time list. Days the product cannot be rented on are grey. The times are those of the working hours.
   The minimum (and maximum) is written under the title. Times are shown in the business time zone; when the visitor's
   own clock differs, a thin line ("Time in Kyiv") lets the visitor switch the display to the browser's time.
2. A quote line shows the rental time and what is billed (see "Price tiers"). Cards "per day / week / month" with the
   prices of the Item stand before the picker when the Item has such prices.
3. "Add to cart" needs a customer account (a guest is sent to the login and back). The period goes into the cart as a
   line with its hours and is held for `Hold of an unpaid booking`. A second period of the same product replaces the line.
4. The cart's button is "Send rental request": the whole cart becomes one submitted Quotation that waits for the owner.
   Webshop's direct checkout of a cart with a rental is refused.
5. The owner approves with "Create > Sales Order" (and submits it) or declines with "Set as Lost". The customer can cancel
   a waiting request from the link of the "request received" mail. Mails: request received, the confirmation with a
   calendar file for the whole interval, a decline, an expiry notice, a reminder before the start, and a notice to the
   owner with the hours (it opens the Quotation). The request, the confirmation, the decline and the notice show the total
   without VAT.
6. A request waits for the owner at most `Hours to decide on a rental request` (48 by default, 0 = no deadline): the
   machine is then released, the customer is told the request expired, and approving it is refused. A soft limit in
   Booking Settings caps, per product, the requests and holds that are still open (the holds of carts too; an expired
   hold is not counted).

Online payment of an approved order is ERPNext's own, offered only when the site is set up for it. A waiting request is a
Quotation, and ERPNext accepts no payment against a Quotation (the app hides Webshop's "Pay" on a rental Quotation). After
approval the order is an ordinary Sales Order. While online payment is NOT configured on the site the flow is exactly the
plain request: approval, a Sales Order, the owner invoices it; no "Pay" button and no error. Online payment is configured
when ERPNext is 15.126 or later (its portal payment path; on an older ERPNext online payment stays a plain request), Webshop's shop and its checkout are on, the Payments app is installed, and the company has a default Payment Gateway
Account whose gateway has its settings record (a gateway app such as Stripe, PayPal, Razorpay or WayForPay); then the approved Sales Order
page of the customer (and a Sales Invoice with an amount outstanding) has a working "Pay" for the whole outstanding amount,
and the approval mail has a "Pay online" link to the order page. Pay goes to the gateway; a payment makes a Payment Entry and, for an order that
came from the shop cart, ERPNext's automatic Sales Invoice. A cancellation or a refund is done by hand (see AGENTS.md).
Webshop's own "Pay" is a plain link (GET) to ERPNext's POST-only `make_payment_request`, which refuses
it, so the app's order page replaces it with ERPNext's POST form. The order page is the page of Webshop byte for byte only
while Webshop's checkout is off; with the checkout on and payment not configured the page loses Webshop's dead "Pay" link and
its loyalty-points panel, for every order and invoice, goods orders included (accepted by the owner). Webshop's checkout may be switched on only with a Payment
Gateway Account: the Webshop Settings form switches it off itself without one, and a value forced by SQL breaks the login
of every customer. Install this app after Webshop: its cart templates and its order page win only then, and a migrate logs
an Error Log row otherwise.

### Price tiers

Prices are net (VAT is added by the order and the invoice) and are ERPNext Item Prices: one hourly price and, optionally,
a day, a week and a month price of the SAME Item, price list and currency, one Item Price per unit of measure. The unit
must be in the Item's UOM table, and its conversion factor to the hour unit tells which tier it is: 24 is a day, 168 a
week, 720 a month (30 days). The name of the unit does not matter. The hourly price is the first row that is not a tier.
A tier needs the hourly price.

The billable hours (started hours are rounded up, never below the minimum) are priced as the cheapest combination of
whole months, weeks, days and hours counted from the start. At each level the rest is billed as the smaller units or as
one more whole unit of that level, whichever is cheaper, so the total is never above hours x the hourly price, and with
no tier prices it is exactly that. A day is 24 hours of elapsed time.

The cart or order line keeps the billable hours as its quantity and takes an **effective hourly rate**: the tier total
divided by the hours, rounded half up to the decimals of the `rate` field (2 unless the site sets a currency
precision). The line amount (hours x that rate) can therefore differ from the exact tier total by at most hours x half
of the last decimal. Example with prices of 10 per hour, 80 per day, 400 per week and 1200 per month: 219 hours is
billed as 1 week + 2 days + 3 h = 590; the effective rate is 590 / 219 = 2.69 and the line is 219 x 2.69 = 589.11. The
quote, the cart row, the order and the mails (the request, the confirmation, the decline and the owner's notice) all
show the amount of the line, without VAT. A Pricing Rule on a rental line applies
to the tier price. A line whose rate was typed by hand, or came from a quotation line, is left as it is.

### Orders entered by staff

A Quotation or a Sales Order made in the Desk can hold a rental or a booking: the header has a "Rental period" (start and
end), and a line of an Item that has an Offer may carry its own period and its own resource, which overrides the header.
The line's quantity (billable hours for a rental) and a Sales Order line's delivery date come from the period. A draft
holds the period (a Quotation until its `Valid Till`, a draft Sales Order until it is deleted); an overlap refuses the
save; the Sales Order submit confirms the booking; cancel, delete and "Set as Lost" release it. A submitted order cannot
be moved: cancel and amend it. A line of an Item with an appointment Offer works the same, with quantity 1.

### Where it shows in the Desk

- the Item form has a "Rental" tab: the link to the Item's Offer, or the "Make rentable" button (it makes one machine
  named after the Item and a published Offer with a minimum of one hour; a stock Item without stock transactions becomes
  a non-stock Item; an Item with one unit of measure row and no Item Price gets ERPNext's unit "Hour" as its stock unit);
  an Item has at most one Offer;
- the Connections of Item, Employee, Customer, Booking Resource and Booking Offer have a group "Online booking" with the
  Bookings; the Booking list has a Calendar view coloured by status;
- a Workspace "Online Booking" with number cards and charts, and seven script reports (bookings, bookings by period,
  load by resource, upcoming day list, lead time, needs attention, cancellations and no-shows);
- mails are standard Email Templates named "Booking: <kind> (<language>)", edited in the Desk by a System Manager and sent
  in the standard Frappe mail wrapper with the logo and footer of the Email Account (Reply-To of the booker's mails: the
  Offer's address, else the one in Booking Settings); the print formats "Booking Confirmation Slip" and "Booking Day List" use the Letter Head
  and the Print Style; reports use the standard report print;
- a busy-time feed read from a calendar address (ICS), the usual Frappe REST API, and a webhook payload helper (a fixed
  set of fields; Frappe's own Webhook DocType can be pointed at it).

## Requirements

Frappe v15 or v16 with the ERPNext of the same version. ERPNext is required (the Item of an Offer is an ERPNext Item); installing the app installs
ERPNext on the site when it is available on the bench. Webshop is optional: it switches the rental through the shop on.
Website Kit is optional and the two apps do not need each other.

Install it from the Apps tab of your site (or `bench get-app` and `bench install-app` on your own bench), then open
Booking Settings, choose the business time zone and switch Public booking on. Nothing is public while that switch is off.
While it is on, the booking pages appear in the site menu as "Online booking" (a standard Top Bar Item of Website
Settings). With ERPNext, "Create a Lead for a confirmed booker" is on by default on a new install (not changed on existing
sites). A confirmed booker is linked to an existing Customer through a Contact with the same e-mail address; a Customer
that only has the e-mail on the Customer record itself is not matched and gets a Lead (when switched on). The app makes
no Customer and no Sales Order of its own (the Customer of a shop request is made by Webshop for a first-time shop user).

## Demo data

"Create demo data" in Booking Settings (a button for a System Manager or a Booking Manager) makes a small sample business
with pictures: three services, three resources and sample bookings, in the language of the user who clicks (else the
site language). It sends no mail. It writes no business name, colour, footer, contact, language or time zone; it only
publishes three bookable services until removed, and fills the setting "Price list of rentals" when that is empty. With
Webshop installed it also adds three rental products (mobile cranes of 25, 50 and 100 t, each an Item with a published
Website Item, specifications, a picture, an hourly Item Price and a day, a week and a month price in a price list named
in the demo language: "Demo rental", "Демо оренда" or "Демо аренда"), their machines, a working-hours schedule for the
25 t only, and three rental offers; without Webshop the rentals are skipped and the message says so. "Remove demo data" deletes everything the demo made, and refuses while a real
booking, order or quotation uses a demo service, resource or rental Item. The demo is made by a background job (a
worker must run): the button answers at once, a progress bar follows and then the result. A demo that a stopped run left
half-made is removed and made again by the next "Create demo data".

## Not included

Payments of its own (online payment is ERPNext's, see above; the Payments section of Booking Settings has nothing behind
it), refunds and a deposit instead of the whole amount,
Google and Microsoft calendar connections (only a read-only ICS busy-time feed and the calendar file in the mails exist),
and SMS.

The code is written from scratch for this app; no code of another scheduler or of Webshop is copied.

## Tests

Unit tests (no Frappe, no site):

```
pip install pytest pytest-cov tomli tzdata jinja2
pytest --cov
```

Integration tests need a bench with the app installed on a throw-away site (never a site with real data). Copy the
app to `apps/foss_booking`, `pip install -e apps/foss_booking --no-deps`, add the line `foss_booking` to `sites/apps.txt`, then
ALWAYS clear the cache before the install (with a warm module cache `install-app` syncs no DocTypes):

```
bench --site <site> clear-cache
bench --site <site> install-app foss_booking
cd sites && ../env/bin/python ../apps/foss_booking/tests/integration/run_all.py <site>
```

Mail only reaches the Email Queue and is never sent. See `AGENTS.md` for the rules of work in this repository.

## Licence

Copyright (c) 2026 Andrii Tkachenko. Licensed under the GNU AGPL-3.0-or-later; versions released before this change remain available under the MIT licence they were published with. See `LICENSE`.
