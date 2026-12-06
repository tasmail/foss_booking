# Online Booking (foss_booking)

Online booking for Frappe and ERPNext v15: customers book a time with a person or a team on a page of your site, and
the business sees every booking in the Desk. MIT licence.

## What it does

For customers:
- a public booking page (default address `/book`) with the services, a month calendar and the free times in the
  visitor's own time zone, a booking form with the questions of the service, and a booking number;
- confirmation by e-mail link, a calendar file (.ics) with every booking mail, reminders, and cancel or reschedule by a
  link in the mail, also without JavaScript (a one-time page that lists the bookings of an address);
- pages and e-mails in Ukrainian, Russian and English, in the look of the website, usable on a phone and with a keyboard;
- an embed for another site (one script tag; with a service address it frames that service, without one the list of services), the customer's right to download or delete their data.

For staff:
- services (duration, buffers, minimum notice, price), resources with working hours, holidays and time off,
  teams (the customer chooses, round robin, or all at once), questions per service;
- on a Booking form a manager or the booking's own resource can reschedule it (the customer gets the usual
  reschedule mail); only a cancelled or completed booking can be deleted;
- a service can be a rental (Booking mode Rental): the customer picks a start and an end by the hour, up to 31 days;
  the unit (a Resource needs no schedule) is held for the whole span and every rental waits for the owner's approval
  (a rental is requested only on the Webshop product page of its Item: start and end by date and time, a quote, the cart, the
  request; a rental service has no public booking page, is not in the list or the embed, and its page address answers 404;
  the open requests per rental service are capped by a soft limit in Booking Settings; the mails say From and Until (a request, the approval with a calendar file for the whole
  interval, a decline, a reminder before the start, and a notice to the owner with the hours; the request, the approval, the decline and the notice show the total without VAT); the Item
  Price rates follow); a machine without a schedule of its own uses the one
  that applies to its product, then to its item group (ERPNext) or its parent groups, then the default for all, else it
  is available round the clock (set under "Applies to" on a working-hours schedule);
  with ERPNext, when the owner approves a rental of a service linked to an Item, the booker gets a Customer (from his Lead
  when there is one; an existing Contact is linked) and ONE draft Sales Order for the billable hours at the rate of the
  request, never submitted (the manager adds transport or an operator); a rental confirmed any other way gets none. When
  a booker asks for the erasure of his data, a Customer the booking made, its draft order, Contact and Lead are deleted
  if Frappe's own link check finds nothing else that uses the Customer (another booking, a submitted order, an invoice,
  a quotation, an opportunity, ...); otherwise it stays with its name, e-mail and phone anonymised. Submitted orders and
  invoices are never changed: the Customer's docname usually equals the booker's name and stays in them, so for a
  Customer that accounting records use, erasure is limited by those records; a rental whose order the manager
  submitted but has not invoiced is therefore erased through this anonymising branch even under the keep-paid policy.
  Only the booking that makes the Customer is flagged: a later booking of the same booker reuses the Customer and
  does not delete it;
  a rental request waits for the owner at most `Hours to decide on a rental request` (48 by default, 0 = no deadline)
  from the e-mail confirmation: the machine is then released, the customer is told the request expired and approving
  it is refused; other services that need approval have no deadline;
  rental through the Webshop cart (when Webshop is installed): the page of a rental product (a Website Item whose Item
  belongs to a published rental service) shows a period picker (start and end, date and time) in place of "Add to Cart";
  the period goes into the cart as a line with its hours and is held for `Hold of an unpaid booking`; a second period
  of the same product replaces the line; the cart needs a customer account (a guest is sent to the login and back);
  the cart's button is "Send rental request": the whole cart becomes one submitted Quotation that waits for the owner,
  who approves with "Create > Sales Order" and declines with "Set as Lost"; the customer can cancel a waiting request
  from the link of the "request received" mail; Webshop's direct checkout of a cart with a rental is refused;
  online payment is only possible after approval: on the Webshop order page only when Webshop checkout is on with a
  Payment Gateway Account (checkout on without one breaks the login of every user) and the "Pay" of an order is allowed
  to portal users (stock ERPNext refuses it; `fossdoc_shop` overrides it); otherwise the owner sends a standard Payment
  Request or an invoice; install this app after Webshop (its cart templates win only then; a migrate logs an Error Log
  row otherwise);
- a double booking is closed in the database, not only in the page;
- e-mails as standard Email Templates ("Booking: <kind> (<language>)", edited in the Desk by a System Manager, sent in the standard
  Frappe mail wrapper with the logo and footer of the Email Account), a Workspace with number cards and charts (the charts use the default brand colour), script reports (bookings, load, upcoming day, lead
  time, needs attention, cancellations), print formats that use the Letter Head and the Print Style, a busy-time feed read from a calendar address (ICS), and the
  usual Frappe REST API, and a webhook payload helper (a fixed set of fields; Frappe's own Webhook DocType can be
  pointed at it).

## Requirements

Frappe v15 and ERPNext v15 (required: the Item of an Offer is an ERPNext Item; installing the app installs ERPNext on the
site when it is missing). Webshop is optional. Install it from the Apps tab of your site (or `bench get-app` and `bench install-app` on your own
bench), then open Booking Settings, choose the business time zone and switch Public booking on. Nothing is public
while that switch is off. "Create demo data" in Booking Settings (a button for a System Manager or a Booking Manager)
makes a small sample business (it sends no mail); "Remove demo data" deletes it again, and refuses while a real
booking uses a demo service or resource. On a live site the demo overwrites the public settings (business name, brand
colour, consent text, footer, contact e-mail, default language) and publishes three bookable services until removed.
With ERPNext and Webshop both installed the demo also adds three rental products (mobile cranes of 25, 50 and 100 t, each an
Item with a published Website Item, specifications and an hourly Item Price in a "Demo rental" price list, with their
machines, a working-hours template for the 25 t only, and three rental services); without them the rentals are skipped
and the message says so. Removing the demo deletes all of it, and is refused while a real booking, order or quotation uses a
demo rental service or Item.

While public booking is on, the booking pages appear in the site menu as "Online booking" (a standard Top Bar Item of Website Settings), and they take the header, footer and colours of the website (and of Website Kit when it is installed). Neither app needs the other. With ERPNext installed, "Create a Lead for a confirmed booker" is on by default on a new install (not changed on existing sites). A confirmed booker is linked to an existing Customer through a Contact with the same e-mail address; a Customer that only has the e-mail on the Customer record itself is not matched and gets a Lead (when switched on).

The code is written from scratch for this app; no code of another scheduler or of Webshop is copied.
User documentation is published with the release (the address is set where the app is listed).

## Not included yet

Payments (a later release), Google and Microsoft calendar connections (only a read-only ICS busy-time feed and the
calendar file in the mails exist), and SMS. Nothing here claims them.

## Tests

Unit tests (no Frappe, no site):

```
pip install pytest pytest-cov tomli tzdata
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
