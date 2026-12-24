# AGENTS.md

Rules for AI coding agents and humans working in this repository. The design and the milestones of the app are in
`docs/booking/plan.md` of `tasmail/erpnext-infra`; the rules of that repository's `AGENTS.md` apply here too.

## Architecture (as built on `main`)

The owner-confirmed redo plan (PR1-PR7, the FB-1..FB-6 follow-ups and the price tiers) is merged. The rules below are the
state of the code; "Scope and status" gives the details of each part. A new change keeps these rules.

- **One product set.** Booking pages (list, offer, confirm, manage, my-bookings, my-data, error) are ordinary website pages on the
  site shell: the renderer builds on Frappe `BaseTemplatePage`, renders the page body as a fragment and places it into
  `templates/booking_shell.html`, the one child of `templates/web.html`, so the header, footer, menu and
  theme come from Website Settings and `website_kit`. The app renders no header, footer, tokens, fonts or CSP of its own and has no style
  settings (brand colour, logo, footer text). It does not depend on `website_kit`; the only link left is the discovery hook `website_kit_partners`
  (sitemap, `llms.txt`), and there is no shell hook. The menu entry is a standard Top Bar Item. Token pages keep `no-store` and a no-referrer meta tag.
- **Native ERPNext first.** Mails are Email Template records sent with `frappe.sendmail` (standard wrapper, Email Account logo and footer),
  print is Print Formats with Letter Head, reports are standard reports and standard report print. Before building a custom mechanism,
  use the platform one.
- **Names.** Booking Offer (rules record; a rental Offer belongs to exactly one non-stock Item) and Booking Resource (a person or a
  machine); the patch `foss_booking/patches/rename_to_offer_and_resource.py` renamed the earlier DocTypes, the role, the fields and the
  reports (PR1). One Item has at most one Offer. `{{ specialist }}` in an owner-edited mail text is still filled (alias of `{{ resource }}`).
- **Requirements.** ERPNext is required; Webshop is optional and switches the shop rental on.
- **One order entity.** The Sales Order. Backend orders are a Quotation or Sales Order with the rental period on the header and an
  optional period and resource on a line; a desk draft holds the period and the Sales Order submit confirms it. Rental through the
  shop is the standard Webshop cart sent as a submitted Quotation request; the owner approves with "Create > Sales Order" and
  declines with "Set as Lost". The app creates no Customer and no Sales Order of its own.
- **Rental has one entry: the Webshop product page.** A rental Offer has no public page, is not in the list or the embed, and is
  requested only through the period picker of its product (cart, request, owner approval).
- **Online payment is ERPNext's, offered only when configured.** The app has no payment code of its own (no gateway, no
  amount, no booking of money); it adds ONE page, the order page `templates/pages/order.py` and `.html`, that shows a working
  "Pay" on the approved Sales Order when the site is set up for online payment, and nothing otherwise (see "Payment" below).
- **Embed.** The embed for other sites stays the one standalone page (own small stylesheet, no header or footer, `frame-ancestors` from the
  allowed origins).

Full list of the confirmed rules: `docs/booking/plan.md`, section 0c, of `tasmail/erpnext-infra`. The cross-app gates of that repository's
`AGENTS.md` ("Cross-app work": assembled-site visual gate, plan against code, documents after owner acceptance, demo rule) apply to every PR
that changes a public page, a mail, a print form or the widget. Here the assembled site has frappe, erpnext, webshop, builder, website_kit
and foss_booking, and the demo is `foss_booking/demo.py` and `demo_rentals.py`: they write no brand, footer, contact or language field and
create content in the language of the creating user (else the site language), with a picture for each item.

## Scope and status

The paragraphs below describe the code of `main`. The earlier own design tokens, mail layout, header and kit bridge no longer
exist; where a paragraph names a PR it only dates the change.

Hourly rental: `foss_booking/rental/` (pricing, rates) and `demo_rentals.py`. An approved request makes no Sales Order of its own any more
(PR5). The entry to a rental is always a PRODUCT (owner decision, FB-6): a rental is requested only on the Webshop product page (period
picker, cart, request). A Booking Offer in Rental mode is the rules record behind that product: it is not on the public list `/<route>`
or the embed list, and it has no public page (`/<route>/<slug>`), no embed page (`/<route>/embed/<slug>`), no slot picker and no booking
form; these answer the neutral 404 (`pages.service.get_event` refuses a rental; no redirect to the product page), and its `route` field is
empty. The pages of an existing rental Booking (manage, cancel, confirm, the token links of the mails) still work; the "Book again" button
is for appointments only. `pages.service.rental_interval` stays: the product picker (`shop.py`) uses it.

Shop rental (PR6): `shop.py` (rules in `shop_logic.py`), `public/js/rental_picker.js` and the Webshop template overrides
`templates/includes/cart/cart_items.html` and `place_order.html`: they include Webshop's own template and add only the period row of a
rental line (its +/- hidden) or the rental button; no Webshop markup is copied (Webshop is GPL-3, this app AGPL-3.0-or-later). Webshop's templates are
overridden only while this app is installed AFTER Webshop (Frappe's loader takes the last installed app unless `template_apps` is set):
`install.check_cart_templates` (after install and migrate) writes an Error Log row when Webshop's templates win; our templates carry
`data-fb-cart-template`. The order page `templates/pages/order.html` is the same kind of override: the route of a page (its
controller) follows the installation order alone, `template_apps` changes only the template source. With `template_apps` listing this
app first but Webshop installed later, the route is Webshop's (its controller sets no `order_base_template`) and the template is ours:
it then extends Webshop's page (`{% extends order_base_template or "webshop/templates/pages/order.html" %}`), so /orders, /invoices
and /quotations keep working but there is no Pay form. The check logs the app whose `order` page wins when it is not this one
(install foss_booking after webshop) and, when this app's page wins, names every other app (not ERPNext, not Webshop) whose own
`templates/pages/order.*` it replaces (for example `fossdoc_shop`: install this app before it to keep that page). The product page of a published rental Item gets the period picker through `update_website_context` (root
`data-fb-rental-picker`, the quote only inside its `data-fb-quote`, empty as served, no price of its own: the contract `qa_verify`
`booking_shell.product` of `tasmail/erpnext-infra` checks). The quote's rate is ERPNext's `get_item_details` for a cart Quotation (the cart's currency rates: the list's currency to the company's, so a price list in another currency is quoted as the cart line), the
function that prices the cart line, so pricing rules apply to both alike. The cart is the Webshop Quotation (`order_type` "Shopping
Cart", which `orders.py` leaves to `shop.py`); its rental line holds the period as an "Order line" Booking ("Pending confirmation",
`hold_minutes_unpaid`); "Send rental request" always submits it (also with `save_quotations_as_draft`), the holds then wait for
`owner_decision_hours` (0: no deadline) and the "request received" (per rental line) and owner mails (opening the Quotation) go out; the
Sales Order submit of `orders.py` confirms; "Set as Lost" or the customer's cancel from the mail's manage link releases. The customer may
not move a request's Booking, and may not cancel or move one that a Sales Order took (contact the business); the manage page offers the cancel and reschedule buttons and the cancel/reschedule sentence only when the server would allow them (one rule, `booking_core.logic.order_keeps_booking` and the cutoff) and otherwise tells a confirmed booking's holder to contact the business. After the decision deadline
the customer is told the request expired, but `/quotations/<name>` shows it open until ERPNext's job marks it Expired after `valid_till`. Customer mails follow the page language at hold time (the picker sends it as `_lang`, kept as the Booking's `booker_language`) when the Offer offers that language (or limits none), else Booking Settings `default_language`; owner mails always follow `default_language`.

The picker is a date-time component (FB-4), not native fields: each end of the period is a date button that opens a month calendar
(range: the end calendar knows the chosen start) and a time list. Days the product cannot be rented on are grey and not selectable; the
times are those of the working hours on the slot step; the minimum (and maximum) rental is written under the title. The days come from
the guest-readable GET `foss_booking.pages.api.rental_days(item_code, month, start)`: UTC instants by business-zone date, the zone name,
no personal data, counted per client address (`LIMITS["days"]`) and cached like `slots` (dropped by any change of a Booking of the
offer). It is built on the engine that checks the period: `engine/rental_days.py` (pure; tests compare it with `rental.free_units` and
`rental.check_interval` on random cases) and `rental/days.py` (the answer); booking semantics are unchanged and the final word stays
with `shop.quote` and `shop.add_to_cart`. The four fields `start_date`, `start_time`, `end_date`, `end_time` are hidden inputs holding
the wall clock of the business zone. Times are shown in the business zone; only when the browser's clock differs a thin line (`Time in Kyiv`, `Час за
Києвом` in Ukrainian: the place only, no offset) lets the visitor switch the display to the browser's time. The script (`public/js/rental_picker.js`) has
node tests (`tests/js`, run by `tests/test_picker_js.py`; the DOM ones need `JSDOM_PATH`, CI installs jsdom).

Price tiers (FB-5, owner decision of 05.12: hour, day, week, month; prices without VAT):

- Where they live: ERPNext-native, several Item Prices of the SAME Item, price list and currency, one per UOM. The UOM must be in the
  Item's UOM table (ERPNext refuses an Item Price whose UOM is not there) with its length in hours as the conversion factor to the
  hour unit: a day 24, a week 168, a month 720 (30 days). A price row is a tier by that factor (`pricing.unit_hours`), never by the
  name of the unit, so "День", "Day" or any other word works; ERPNext has Day and Week but no Month, the owner makes one. The hourly
  price is the first row that is not a tier (the one row of a site without tiers is that row, whatever its UOM: nothing changes).
  The Offer's `price` stays the last fallback and has no tiers. A tier needs the hourly row (the cart line is priced by it).
- The rule (`pricing.tier_quote`, pure): the billable hours (rounded up, at least the minimum hours) are priced as the cheapest
  combination of whole units counted from the start: months of 720 h, weeks of 168 h, days of 24 h, hours. At each level the part
  left is billed as the smaller units or as one more whole unit of that level, whichever is cheaper (a tie takes the whole unit);
  a level may be skipped; so the total is never above hours x the hourly rate, and it equals the hourly total when there is no tier.
  A day is 24 hours of elapsed time: a calendar day over a clock change is 23 or 25 h and is priced as such. A missing tier is
  skipped. The total is exact (`Decimal`) and is rounded once, at the line.
- The line (`orders.tier_line`, called by `shop.before_validate` for the cart and `orders.before_validate` for Desk documents, rental
  Offers only): the quantity stays the billable hours (all the checks of PR5 and PR6 keep working) and the list rate and the rate become the
  effective rate, tier total / hours rounded to the decimals of the `rate` field (`rates.field_places`: 2 unless the site sets a
  currency precision), so quantity x rate is the tier total. Taxes are ERPNext's, on the net amounts. A line that is not
  list-priced (a rate typed by hand, or taken over from a quotation line, so a Sales Order made from an approved request keeps
  the quoted price), a document in another currency than its price list, an Item without tier prices and a period the tiers do
  not make cheaper are left to ERPNext, exactly as before. The Booking snapshot (`rates.price`) stores the same effective rate; it
  does not apply Pricing Rules, so the mails take the amount of the order line instead (below). Maximum deviation of the line from the tier total: hours x half of the last
  decimal of the rate, e.g. 0.84 for a week and 3.6 for a month at 2 decimals; whole-unit periods of the demo prices are off by a
  few cents; it is exact to the cent for every period up to 744 h with 6 decimals. The quote shows the amount the line will hold,
  so quote, cart, order and notice always agree.
- A Pricing Rule on a rental line works on the tier price: Webshop clears the cart line and ERPNext fetches the hourly list rate
  and the rule again (rate = hourly price less the rule), then `tier_line` runs. A line carrying a rule (`pricing_rules` set) is
  list-priced when its rate is what the rule makes of its list rate (`shop_logic.shop_rate`: margin first, then the discount; to the
  rate's decimals); the tier rate then becomes the list rate and the rate is the rule applied to it, which is what ERPNext
  computes on validate (it prices a ruled line from its list rate: no discount twice). A rate typed by hand is never taken for a
  rule's, also not when ERPNext has turned a rate above the list rate into an amount margin: only a line that carries a rule
  counts. `tests/erpnext_fake.py` transcribes the order of work of Webshop and ERPNext the unit tests run against; the integration
  scenario `km` runs the same on a site (cart, request, Sales Order, Desk Quotation).
- The amount (owner decision, prices without VAT, the shop's money format): the rental row of the cart page says the amount of the
  line, when it is not zero, whatever "Show Price in Quotation" of Webshop says (`templates/includes/cart/cart_items.html`); the mails
  "request received", "confirmation" and "declined" of a rental and the notice to the owner show it as the summary row "Total
  (without VAT)" (`content.AMOUNT_KINDS`, `send._amount_text`): the amount of the submitted Sales Order line of the Booking once
  there is one (a draft one may still be edited, a cancelled one is no order), else of its Quotation line (so it is the quote's, the
  cart's, the Quotation's and the Sales Order's number, rules and tiers included), else the stored snapshot of a Booking without an
  order. The cart row and the mails read `net_amount`, not `amount`: when a tax row is included in the print rate `amount` is the gross line, while
  `net_amount` is the line without that tax; without such a row they are equal. `net_amount` also holds the share of a document
  discount that ERPNext distributes into the lines (discount on the net total); the quote and the snapshot know no document
  discount, so with one the mails and the cart row show the discounted number, as the Quotation and the Sales Order do. Mails of
  appointments are unchanged.
- The confirmation mail after an approval has no plain token at hand (only its hash is stored), so it issues a new one for its manage
  link (`send._booker_token`); the hash replaces the stored one only after the mail is queued, so a send that queues nothing leaves
  the old link alive. The old link, that of the cancel button of the "request received" mail, stops working at the approval: the
  confirmation carries the new one. Reminders keep the id-only link on purpose.
- The quote (`shop.quote`, the existing endpoint) writes `Billed: 1 week + 2 days + 3 h = total` when the tiers make the period
  cheaper (units spelled in English, short in uk and ru), else the old `N h at R per hour` line; the picker script shows lines as
  text and is unchanged.
- The tiers block (`shop_logic.price_tiers_html`, cards PER 1 DAY / WEEK / MONTH from the Item Prices that exist, in the shop's money
  format, list prices) stands in FRONT of the picker form, never inside it, so the contract of `qa_verify` `booking_shell.product`
  holds (no money in the picker outside `[data-fb-quote]`); it does not use the class `product-price` (the shop's own price block
  stays on the page once). Webshop's `get_price` takes the first Item Price of the list in the order of the DocType (`modified`
  ascending), so the hourly row must be the oldest edited: the `on_update` of an Item Price (`rates.hourly_first`, for an Item with
  an Offer) moves the day, week and month rows of the list that are not newer than the saved hourly row to just after it (their
  `modified` only: no event, no new editor), so the product page, the list, the wishlist and the variant selector keep showing the
  hourly price after it is edited in the Desk.
- The demo gives each crane a day, week and month price (8, 40 and 120 hours of the hourly rate) in the units of the demo language
  (День, Тиждень, Місяць; Day, Week, Month), made and removed with the demo registry; its longest rental is 744 h.

Pictures (FB-3): `Booking Offer.image` (Attach Image) is shown on the list of services and on the service page, else the image of the linked
Item; `Booking Resource.photo` is the avatar in the resource choice (radio cards when any resource has a photo, else the select) and in the
booking summary. Only a PUBLIC file (`/files/...`) is ever shown (`pages.logic.public_image`); the alt text is the translated title. A rental
Offer has no public page, so its image is for the Desk and the Item only. The demo attaches drawn illustrations (`public/images/demo`, SVG
source and the PNG that is attached) as registered public Files; `_detach_real_files` also covers Booking Offer and Booking Resource.

Payment (K3, owner decision "variant B"): ERPNext's online payment of the approved order, offered ONLY when the site is set up for it;
the app has no payment code of its own and no text may promise payment where it is not set up. A waiting request is a Quotation and
ERPNext accepts no payment against a Quotation: the app hides Webshop's "Pay" on a rental Quotation (`shop.order_page`, a style in
the head, so it also holds while Webshop's own page is drawn). After an approval the order is an ordinary Sales Order.

- Not configured (the default): the flow is EXACTLY the plain request (Quotation, approval, Sales Order, the owner invoices or sends a
  standard Payment Request from the Desk): no "Pay", no error, no order link in the mail. Configured means ALL of
  (`payment.configured`):
  1. Webshop is installed with its shop (`enabled`) AND its checkout (`enable_checkout`) on;
  2. the Payments app is installed;
  3. the portal payment path of ERPNext exists (`payment.portal_payment_path`: `get_portal_payment_args` can be imported from
     `payment_request`, ERPNext 15.126 and later; found by the function, never by a version string). Before it a customer needs the
     right to create a Payment Request (ERPNext 15.125: `get_payment_details` asks `frappe.has_permission("Payment Request",
     "create")` and `make_payment_request` has no portal branch), a stock Customer has none, so Pay cannot work and the site stays
     the plain request, page and mail alike;
  4. ERPNext's `get_gateway_details({company})` finds a Payment Gateway Account (the DEFAULT one of the company, else any default: it
     is the account the payment is really made through, NOT `Webshop Settings.payment_gateway_account`) and its Payment Gateway has
     its settings record, found as the Payments app finds it (`get_payment_gateway_controller`): with a controller named, the record
     `gateway_settings` / `gateway_controller` must exist; with none (Razorpay, PayPal, Paytm, Paymob: single records) the DocType
     `<gateway> Settings` must exist (no call to a gateway). A gateway that has neither never shows a dead "Pay".
- The page (`templates/pages/order.py`, `.html`): it calls the page controller of Webshop (of ERPNext when Webshop is not installed),
  sets `enabled_checkout = False` (Webshop's "Pay" is a plain link, GET, to ERPNext's POST-only `make_payment_request`
  (`@frappe.whitelist(methods=["POST"])`), which refuses it with "Not permitted": it never worked) and, only
  when `payment.order_payable(doc)` and ERPNext's `get_payment_details(doc)` (website permission, amount over zero) both say yes,
  sets `pay_form`, `pay_amount` and `csrf_token`; the template then draws ERPNext's own POST form (CSRF token, `dn`, `dt`,
  `submit_doc=1`, `order_type=Shopping Cart`) above Webshop's page. Before the POST `public/js/order_pay.js` (loaded with a
  `?v=` hash, like the booking pages' scripts) asks the same page again (a GET): when that page no longer draws the form (the
  order was paid in another tab) or is refused or is the login, a short notice (uk, ru, en) replaces ERPNext's generic error
  page; otherwise the form is sent natively with the fresh token (the gateway redirect is untouched), also when the check
  itself fails. Without the form the output is the base page byte for byte ONLY while Webshop's checkout is off (and on a site
  without Webshop). With the checkout on and payment not configured, `enabled_checkout =
  False` also removes the dead GET link of the base page and hides its loyalty-points panel for EVERY Sales Order and Sales Invoice,
  plain goods orders included (the panel shows an input only for a customer with a loyalty program, and its script rewrites the
  same GET link, so it could never work). The owner accepts this side effect (K3).
  A Sales Order gets "Pay" while `per_billed` is 0 and its status is not Closed or On Hold; a Sales Invoice with an outstanding amount;
  never a Quotation; the amount is the WHOLE outstanding amount (grand total less the advance, as ERPNext computes it; no deposit, no
  partial payment). K1: without Webshop the page of ERPNext is rendered as it is (it draws its own form) and nothing is added. The check
  of the payment settings never breaks the page: a failure is logged and the page is the plain one. The loyalty points of Webshop are
  not supported (the form is ERPNext's whole-amount form).
- The payer: ERPNext's portal payment rebuilds the request from the order and drops the address of the payer, so the Payment Request
  would take the OWNER of the order (a staff user) as `email_to` and send it to the gateway as the payer. The `before_insert` hook of
  Payment Request (`payment.payer_email`, only when ERPNext flags it `portal_payment`) sets `email_to` to the customer who pressed Pay.
  ERPNext 15.126 and later set that flag (the portal branch of `make_payment_request`, `get_portal_payment_args`); before that the
  app offers no payment (`configured`), so the hook is never reached with a customer. The unit test keeps it; the integration
  check of the payer is part of the 15.126+ half of `kn`.
- The mail: the confirmation mail of an approved shop rental gets one summary row, "Pay online" with the address of the order page
  (`/orders/<name>`), only when the order can be paid online now (`payment.order_link`: the state rule of `order_payable`, ERPNext's
  `get_amount` above zero and `payment.order_page_wins`: the page `order` the site serves is ours, the same test as
  `install.check_cart_templates`, looked up once per request; with Webshop's page the link would land on its dead GET Pay); texts in
  uk, ru, en, no technical words. The row is the words "Pay online" ("Сплатити онлайн", "Оплатить онлайн") as its label and the
  address as its value and link: Frappe's text part keeps the words of a link and drops its address, so a client that shows
  only the text must find the address in the row itself (as the video-room row does). NEVER an amount: the "Total (without VAT)" row of the mail is
  the net amount of the request, while Pay charges ERPNext's `get_amount` (the rounded total less the advance, WITH VAT), so an amount in
  the pay row would contradict it; the order page shows the sum to pay. The calendar file's text takes the label and the value of the row.
  An Email Template that the owner edited keeps its text and still shows the row (it is a summary row, not a placeholder).
  `order_payable` is the ONE rule of the page and of the mail: the state of the order (not billed or Closed), the site is configured
  (including the portal path) and `get_amount` above zero; the mail link is `order_payable` plus the route test, the page is
  `order_payable` plus ERPNext's `get_payment_details` for the customer's own session (the mail is made in the session of the staff
  and has no customer to ask): the app copies no rule of ERPNext, it calls `get_amount` (twice on the page: in `order_payable` and in `get_payment_details`).
  Known limit: the mail cannot ask whether the recipient may see the order, so for a recipient who may not see the order the link
  leads to a page without the form (a unit test keeps this divergence).
- After payment (ERPNext's): the Payment Entry is made and submitted against the Sales Order (the advance) and, because the Sales Order of
  a shop request has `order_type` "Shopping Cart" (an integration check asserts it), ERPNext also makes and submits a Sales Invoice for
  the whole order with the advance allocated (accepted, owner decision Q4), after which the entry references that invoice (look the
  entry up through the invoice); a Sales Order made on the Desk (`order_type` "Sales") gets the Payment Entry only: it is payable all the same, but
  ERPNext's `make_invoice` reads the `order_type` of the Sales Order itself, so no automatic Sales Invoice is made for it. The customer lands
  where Webshop Settings "Payment Success Url" says: Orders (the default of a fresh Webshop) `/orders`, Invoices `/invoices`, My Account
  `/me`; with the field empty `/orders/<name>`. The booking is confirmed at the Sales Order submit and payment changes
  nothing in it. Webshop's override of `on_payment_authorized` books NOTHING when the session user is a Guest or Webshop's shop is
  disabled. Which user runs it is gateway-specific. Read in the sources: Stripe (`finalize_request`), PayPal (`confirm_payment`,
  allow_guest) and Razorpay (`order_payment_success`, allow_guest) call it in the payer's own browser request (a payer who is not
  logged in is a Guest and nothing is booked; their webhooks, PayPal `ipn_handler` and `razorpay_subscription_callback`, only handle
  subscriptions); `wayforpay_app` calls it from the gateway's server call and sets the user to Administrator first (`kn` simulates
  that). Paytm, Paymob and other gateways are not read.
- Cancellation and refund are by hand, nothing is built. After a payment the order is cancelled in this order: cancel the Payment Entry,
  then the Sales Invoice, then the Payment Request, then the Sales Order (an unpaid Payment Request, made by an earlier press of "Pay",
  also blocks cancelling the Sales Order until it is cancelled; pressing "Pay" again cancels an old unpaid request and makes a new
  one for the whole amount); the money is returned in the gateway. The window "Cancel + Amend before billing" of an order closes at
  payment. A Booking cancelled on the Desk does not touch the documents.
- Gateways, keys and the Webshop checkout switch are the owner's settings on a site and are not made by this app or its tests; the
  integration scenario `kn` uses the offline `wayforpay_app` as a test-only dependency (never bundled with this app) and reports
  its paid half as `NOT RUN` (a count of its own in the summary, neither a pass nor a failure) when it or a company currency it knows is missing.
  The Pay form, the press, the refusals and the payment run only on ERPNext 15.126 or later (`payment.portal_payment_path`, the same
  detection as the app; the scenario grants the customers nothing beyond the role Customer, so the refusal of another customer is
  ERPNext's own); on an older one `kn` (with the test gateway installed, since nothing is configured without a gateway) checks that, with everything else configured, the page has no Pay and the mail no link, then prints
  `NOT RUN kn the Pay form, the mail link, the press, the refusals and the payment: ERPNext < 15.126 has no portal payment path` and the summary counts it. Webshop checkout may be switched on ONLY with a Payment Gateway Account of an enabled
  gateway: the Webshop Settings form switches it off itself without one, a value forced by SQL makes Webshop's `get_party` fail and
  breaks every login, and `qa_verify` `kit.shop.checkout` FAILs it. That the default Payment Gateway Account equals the one chosen
  in Webshop Settings is a separate check for `qa_verify` of `tasmail/erpnext-infra`, not made here.

Unused fields (nothing in this code reads or writes them; do not build on them). Booking Settings: `payment_gateway_account_doctype`,
`payment_gateway_account`, `currency`, `refund_policy_text`, `create_invoice_for_paid`, `use_guard_when_available`, `calendar_mode`. Booking: no
writer for `payment_status`, `payment_reference`, `sales_invoice`, `integration_request`, `created_customer` (staff may edit the first three by
hand, and the privacy code reads `payment_status`, `sales_invoice` and `integration_request`; `payment_reference` is only cleared on redaction).
Dead code, not removed: the branch `_erase_customers` of `privacy/erasure.py` acts only on `created_customer = 1`, which nothing has written
since PR5 (PR #20 wrote it, PR #32 removed the writer); a site that ran a build between the merge of PR #20 and the merge of PR #32 may hold such rows, so removing the branch
needs a SQL count of `tabBooking` where `created_customer = 1` on every site first.

Backend orders (PR5): `orders.py` (`doc_events` of Quotation and Sales Order, rules in `orders_logic.py`) and `booking_core/hold.py`
(`hold_in_tx`/`release_in_tx`: a hold inside the caller's transaction under a savepoint, never a commit; `book()` cannot run in a document
hook). The Custom Fields (`install.order_fields`) put the rental period on the document and an optional own period, unit and Booking on the
line; a line's quantity (billable hours) and a Sales Order line's delivery date come from the period before the controller validates.
A Sales Order submit confirms its Bookings without an Event mirror or contact link (the order and the standard Sales Order calendar are
the record); the Booking desk does not approve an order line's hold. A line's own period and resource (`rental_start`, `rental_end`,
`booking_resource`) win over the header's (`orders_logic.line_period`); a Quotation's hold ends with its `valid_till`, a draft Sales Order
holds until it is deleted; an overlap refuses the save (HTTP 409, `PeriodTaken`); a submitted order cannot be moved ("Update Items" may
not change a rental line): cancel and amend it. An appointment Offer on a line works the same with quantity 1.

Desk visibility: `item_rental.py` adds the "Rental" tab to the Item (Custom Fields made by `after_migrate`: the link to the Item's Offer, or
the "Make rentable" button, `make_rentable`, which makes one machine and a PUBLISHED Offer with the defaults, turns a stock Item without stock
transactions into a non-stock one and, on an Item with one UOM row and no Item Price, changes the stock UOM to ERPNext's "Hour", whatever the site language; the shop pages translate it); `visibility.py` adds the Connections group "Online booking" to Item, Employee, Customer, Booking
Resource and Booking Offer (the Booking's real Link fields `item`, `employee`, `customer`, `resource`, `offer`) and serves the events of the
Calendar view of Booking (`booking_calendar.js`, colours by status, UTC kept). `public/js/item.js` and `rental_order.js` are the Desk scripts.

`foss_booking` ("Online Booking") is our own scheduler for Frappe and ERPNext v15 and v16 (the integration tier runs on both in CI), AGPL-3.0-or-later licence. `required_apps = ["frappe", "erpnext"]`
(since PR1; the Item of an Offer is a Link to ERPNext's Item); Webshop is optional and detected at run time (`frappe_guard` is not integrated, see the hook `foss_booking_form_checks`
under "Anti-abuse of the form"; the app has no gateway code: `payment.py` only reads ERPNext's and Webshop's settings). The booking
(`Booking`) is our DocType and the source of truth, stored as UTC instants; the ERPNext `Event` is a mirror.

Built: the skeleton (milestone M0): hooks, the module, `Booking Settings` with `enabled`, the roles `Booking Manager` and
`Booking Resource`, uk and ru translation files, CI; the pure engine (milestone M1, `foss_booking/engine/`: slots, DST policy, team modes, ICS, tokens; no `frappe` import). The data model and Desk (milestone M2): all DocTypes of plan 1.2, the pure validation rules (`foss_booking/rules.py`), default e-mail texts in uk, ru and en (the seed of the Email Templates), roles and Desk permissions, and the read-only "Preview slots" of Booking Settings (`foss_booking/preview_core.py`, `online_booking/preview.py`). The booking core (milestone M3a, `foss_booking/booking_core/`): the cell table with its UNIQUE key (`unique_booking_cell`, made by `after_install` and `after_migrate`), `get_free_slots`, `book` (single, round robin, collective, seats), holds and `activate_booking`, cancel, reschedule, manual approval, the `expire_holds` job, tokens, the ERPNext link (Lead, customer, one `Event` mirror) and the webhook payload helper, and the Desk actions (staff "New booking", Resource actions). `booking_core/cells.py` is the ONLY module that writes `Booking Slot Cell`. The e-mails (milestone M3b, `foss_booking/notify/`): `content` (pure: kinds, language fallback, the mail values, links, the ICS of each kind, reminder window, rate limit, purge cutoff), `send` (`send_for(booking, kind)` and the hooks the booking core calls after its commit; queued through Frappe's mail queue with `now=False`, the calendar file attached as `invite.ics`), the jobs `send_reminders` (every ten minutes, one `Booking Reminder Log` row per booking, offset and start) and `purge_mail_bodies` (daily). The calendar feed and the data rights (milestone M3c): `foss_booking/calendars/` (pure: `netguard` address rules, `fetch` the SSRF-safe fetcher with an injectable network layer, `busy` the iCal busy-time reader with RRULE expansion, `schedule` cache, backoff and jitter, `provider` the interface; with the database: `connections` refresh, test and the pre-booking re-check that `service.book` calls, `ics_feed`, the job `refresh_calendars`, the Desk button "Test connection"); `foss_booking/privacy/` (pure `logic`; `service` the guest requests and one-time links, `erasure` `erase_booker`, `jobs` `purge_old_data` and `process_data_requests`, `api` the whitelisted POST-only guest endpoints `request_my_data`, `download_my_data`, `request_erasure`, `confirm_erasure`); `booking_core/tzrecheck.py` the daily `recheck_future_bookings`. The feed address is a secret (a Password field) and there is no setting that allows `http`, a private address or a certificate that is not trusted. No webhook sending and no Google or Microsoft connection exist yet.

Design, e-mails, reports (milestone M3d; mails and print moved to the ERPNext standard by PR3). `foss_booking/design/tokens.py` (pure) holds only the light colours of the embed (`LIGHT`, the same values as the fallbacks of `public/css/booking.css`, checked by a test) and the WCAG AA contrast helpers; the pages on the site shell take the site theme (PR2). Booking Settings has no look fields any more (brand colour, logo and footer texts went with PR2); `business_name` stays because the mails read it (else the default Company). The mails have NO own layout: every text kind (`rules.KINDS`) in every language is an Email Template record "Booking: <kind> (<language>)" (48 records, `use_html`), made by `notify/templates.py` from `default_texts` with the booking summary, the buttons (plain `<a class="btn">` links styled by Frappe's mail style sheet) and the policy line inside the template; the installer adds only the missing records and never overwrites one. They are edited in the standard Email Template form by a System Manager (ERPNext's standard permission: a Booking Manager may read them, not write; the app adds no permission of its own); Booking Settings shows the button "E-mail templates" to users who may write them. A Jinja comment at the top of each shipped template names the values of the mail; any other name is printed as written. A template that fails to render is replaced by the shipped one and an Error Log row is written, so the customer still gets the mail. `notify/send` reads a template with `frappe.get_cached_doc` (a mail that a guest triggers must not need the read permission that `get_email_template` checks; a missing record falls back to the shipped one), escapes every value of the context (`templates.escaped`: Frappe's Jinja does not escape) and queues it with `frappe.sendmail(header=[subject, colour])`: Frappe's standard container, the logo (`brand_logo`) and footer of the Email Account, the text part derived by Frappe, `invite.ics` attached, Reply-To = the Offer's address, else the one of Booking Settings, else none. A data mail whose edited text lost `{{ data_link }}` is sent with the shipped text. `notify/wording.py` holds the fixed words and the ONE date format of the mails, the print formats and the pages. The print formats "Booking Confirmation Slip" and "Booking Day List" print `{{ letter_head }}` and `{{ footer }}` and take their look from the Print Style (no own colours, fonts or logo); the reports use the standard report print. The patch `email_texts_to_templates` moved the owner's edited rows of the earlier table "Booking Email Text" into the templates and removed that table. The report columns that hold free text go through `reports.logic.csv_safe` (CSV injection is closed here, not by the Frappe patch level). Reports: `foss_booking/reports/` (`logic` pure: periods, counts, rates, lead time, available and booked minutes; `data` the permission-aware indexed query; `cards`, `charts`, `printing`) and the seven script reports, the Workspace "Online Booking", its number cards and charts and the two print formats under `foss_booking/online_booking/`. A Booking Resource sees only own rows (main or participant), a Booking Manager all; dates are in the business zone; a collective booking is counted once in lists and counts and for every participant in the load. Indexes for the reports are made by `after_migrate` (`ensure_schema`). The refund ToDo of the erasure carries the reserved description prefix `[foss_booking:refund]`; the erasure removes every other ToDo of a booking.

Operational notes of M3c. The feed fetcher never uses a proxy: `HTTP_PROXY` and `HTTPS_PROXY` of the environment are ignored on purpose (a proxy would connect to an address the fetcher did not check). The per-IP limit of the guest endpoints uses Frappe's `frappe.local.request_ip`, which comes from `X-Forwarded-For`: the reverse proxy in front of the site MUST overwrite that header with the real client address (not append to what the client sent), or the limit can be dodged. `Booking.notes` is the booker's own note (exported to the booker, erased, editable by managers only); `Booking.staff_notes` is the staff's internal note (editable by a Booking Resource, never exported, erased). Notes written before `staff_notes` existed stay in `notes`: a staff remark and a booker's note typed there cannot be told apart, so the export of an old booking may include a staff remark.

Public pages (milestone M4, on the site shell since PR2). `foss_booking/pages/` is the whole public side: `logic` (pure: language negotiation, time zone checks, the signed form timestamp, response headers, the month grid and the grouping of slots by the visitor's local day, route matching, credentials), `service` (the Frappe side: services, the picker, `book`, `confirm`, `cancel`, `reschedule`, the new-link request and job, the data links; the ONE implementation used by the HTML routes and the JSON endpoints), `render` (a `page_renderer` hook class on Frappe's `BaseTemplatePage` that answers every path under `Booking Settings.public_route`; no `www` page, so the route can be a setting and no core file is overridden) and `api` (whitelisted JSON: `slots` GET, `book`, `confirm`, `get_booking`, `cancel`, `reschedule`, `send_manage_link` POST). A page body is rendered as a fragment by the app's OWN Jinja environment (autoescape on, a missing value prints nothing; Frappe's web environment escapes nothing and prints missing keys) from `templates/booking/` (root `<div class="fb fb-shell" data-fb-root>`) and placed into `templates/booking_shell.html`, a small child of Frappe's `templates/web.html` (block `page_content`, inside the site's own `<main>`), so the header, footer, menu, theme, fonts and scripts are the site's (Website Settings, Website Theme, `website_kit` when installed); the app renders no header, footer or language switch of its own and its title is escaped before Frappe's title block (which does not escape). The embed (`/<route>/embed/...`) is the one standalone document (`booking/embed.html`: no header or footer, `public/css/embed.css` plus `booking.css`), also for an error inside it. The robots tag of a shell page goes into Frappe's `metatags`, so a site-wide one (the kit's) adds no second tag. One script (`public/js/booking.js`: works inside `[data-fb-root]`, sends `X-Frappe-CSRF-Token` on every request and adds `csrf_token` to every POST form when the site gave the session a token; a signed-in visitor is refused by Frappe without it), one stylesheet (`public/css/booking.css`: every selector under `.fb-shell`, the `--fb-*` colours taken from the kit `--wk-*` tokens, else Frappe's website variables, else light values written there; a few rules against Bootstrap's element styles) and the embed loader (`public/js/embed.js`, served by the route as `/<route>/embed.js`). The language is `?lang=` or `?_lang=`, then the site's own language cookie (`preferred_language`, set by the language switch of the site) or a signed-in user's language, then the browser, then `Booking Settings.default_language`, limited to the offered languages; it is set as `frappe.local.lang`, so the site header follows it. The app sets no cookie of its own; a page on the site shell may set Frappe's guest session cookie like every Frappe page; the embed, the loader and the JSON answers set none. The menu entry is a standard Top Bar Item of Website Settings (`install.sync_menu_entry`, run by `Booking Settings.on_update` and `after_migrate`): while booking is on, one row points to `/<route>`; the app owns only the row whose name it keeps in the site default `foss_booking_menu_row` (a row name survives edits of label and address; `foss_booking_menu_route` keeps the address it was made for) and moves or removes only that row; a row the owner made is never changed, duplicated or removed; a row of the app that the owner deleted stays deleted until the address or the switch changes; `before_uninstall` removes the app's row; an error of the sync (for example a Website Settings that no longer validates) is logged and never stops a migrate. The label is the English source "Online booking", translated by the navbar for each visitor. Page weight: a page on the site shell carries the site's own assets (about 570 KB gzip on the prototype bench against 10 KB of the standalone page before; the same as other shop pages); the embed stays light. The pages work without JavaScript (month and day links, a form POST); the script adds the picker without a reload, the visitor's time zone (`Intl`, checked with `zoneinfo` on the server), the booking form without a page change and the link fragment.

Links of the mails carry the token in the URL FRAGMENT (`/<route>/manage#id=..&t=..`, `/<route>/confirm#id=..&t=..`): a fragment never reaches a server log or a `Referer` header. The page script moves it into a form, removes it from the address bar and sends a POST; a page opened without it asks for the id and the code. This replaces the plan 1.4 idea (a `?t=` address exchanged for a cookie and a redirect), which would have put the token into a logged address and needed a cookie that an embed cannot have. A GET never changes anything and never even looks a booking up; confirm, cancel, reschedule, the calendar file and the data buttons are POST forms. A wrong token, an unknown booking and a booking that is over give the same neutral 404 page. The booking number (`abcd-efgh-ijkl`, the stored `public_id` in groups of four) is shown in the mail summary, on the result page and on the manage page. "Send me a new link" needs only the e-mail address (the number is optional and narrows the list). The request counts, queues a job and answers the same text whatever was typed. The job renews NOTHING: when the address has open future bookings and its daily cap (`max_mails_per_recipient_per_day`, counted only then) allows, it mails ONE message with ONE one-time address `/<route>/my-bookings/<nonce>` (256 bits, only the hash is kept, in the cache, one day, one atomic delete decides who uses it). A GET of that page shows only a button. The POST ("Show my bookings") uses the address up, renews the token of each open booking of the address (at most `LISTED_BOOKINGS` = 10) and shows each booking once with plain POST buttons carrying its number and new token ("Confirm booking", "Open booking"), so a stranger who types somebody's address can cause at most one mail and never invalidates a live link. This page is also the way that works WITHOUT JavaScript (the mail links carry the token in the fragment, which only the script can read): the confirm and manage pages without a fragment offer the new-link form, and every later step is a POST form. A cap that blocks the mail changes nothing. After a booking made by the plain form (no JavaScript) the server answers 303 to `/<route>/<slug>?done=<signed>` (the signed value holds the kind, the start and the public number only: no token, no personal data), so a reload sends nothing again; the page shows the summary and the booking number without the manage link, which is mailed. The JSON path (script) shows the result with a "Manage booking" POST button directly (also used when the booking is confirmed on the page).

Headers (since PR2). Full pages (list, service, token and error pages) are on the site shell and send no `Content-Security-Policy` of their own (the site's fonts, theme and scripts must load), `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`; token pages, every error page (also the neutral 404 of a wrong token) and JSON `Cache-Control: no-store`, and every token and error page carries `<meta name="referrer" content="no-referrer">`, because the Press nginx replaces the `Referrer-Policy` header (`no-referrer-when-downgrade`, seen on kitdemo); every page except the list and the service pages (and those only when `Booking Settings.allow_indexing` is on) `X-Robots-Tag: noindex`. The embed pages keep a strict policy (`default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'`) with `frame-ancestors 'self'` plus the origins of `embed_allowed_origins` (never `*`) and send NO `X-Frame-Options` (it cannot name several origins). The Press nginx adds `X-Frame-Options: SAMEORIGIN` to site responses; browsers ignore it when the response has `frame-ancestors` (HTML Standard; Chromium checked by the prototype, Firefox and Safari by the owner). The loader copes with a refused frame: when the frame does not report its height within eight seconds (a frame header, or an origin that is not in the list) it adds a plain link to the booking page and writes a hint to the console; the docs explain the same two causes.

Anti-abuse of the form: a honeypot field (`company_url`), a timestamp signed with the site's encryption key (HMAC, bound to the service; at least 3 seconds and at most 4 hours old; it is not single use, so the per-address limits are what bound a replay), per client address counters in the cache (`service.LIMITS`: 20 bookings an hour, 300 `slots` and 300 `days` requests (two separate counters), 120 rental quotes and 60 token page requests per 10 minutes, 5 new-link requests an hour, 10 data requests an hour; the address is `frappe.local.request_ip`, so the reverse proxy MUST overwrite `X-Forwarded-For`, see the M3c note), the per-address limits of the core (`max_bookings_per_email_per_day`, `max_open_bookings_per_email`, `max_mails_per_recipient_per_day`, the data mail limit), e-mail confirmation by default (a guest booking is Pending confirmation until the link is POSTed) and the consent box (the moment is stored in `Booking.consent_at`). A guest POST has no session token, so Frappe's CSRF check does not apply to it; the signed stamp is what a blind cross-site form lacks. `send me a new link` counts, queues a job and answers the same text for every id and address; the job replaces the token (the old link dies) and mails the new one only when id and address match an open booking. CAPTCHA extension point (a CAPTCHA app such as `frappe_guard` may use it; none is integrated): an app lists a function in the hook `foss_booking_form_checks`; it gets `(form, client address)` and returns False to refuse the form (403). 

Who wins at the public address. The booking pages are a custom page renderer, and custom renderers run BEFORE the site's own (`www` pages, web pages, web forms, redirects), so while Online Booking is on its pages win and a page of the site at the same address cannot be reached. `shadow.site_resolves` asks the site's renderers (this app's is switched off for the question). Saving Booking Settings with a CHANGED address refuses a reserved name or an address the site already serves; with an unchanged address it only warns (an existing install keeps saving), and `shadow.warn_if_shadowed` writes an Error Log row once a day (after each migrate and from the daily job) while the booking pages hide a page. The fallback brand colour of the embed (and of the pages on a site with no theme colour) is a blue-violet (`#4a3fb0`, light) so that the red danger tone of a destructive button is far from it in hue (a unit test requires 25 degrees).

Facts to read on every deployed site (not verifiable on the dev bench): (1) read the response headers of an embed page and of a normal page on qa (`curl -sI`), see above; (2) the reverse proxy must OVERWRITE `X-Forwarded-For` with the real client address, or every per-address counter (`service.LIMITS`, the form, the picker, the token pages, new link, data rights) can be dodged by a changed header; (3) `/assets/foss_booking/` (the script and the stylesheet) stays reachable while `enabled` is off: only static files of the app, no data, but it is not a 404; (4) the customer docs must say that an embed needs the site to be listed in the allowed origins and that the page script needs JavaScript only for links from e-mails and for the picker without a reload.

Cost of the slot picker: a month of slots is cached for 20 seconds per (service, resource, version, month range of the visitor's zone) and the version moves on any change of a Booking, so the cache is bounded by the zones and months a client can name and is dropped by a booking; the picker (`slots`) is also limited to 300 requests per client address in 10 minutes (`days` has its own counter of 300). Measured on the dev bench (50 resources, round robin, 90 days): the whole horizon 0.46 s, one month 0.4 to 0.6 s cold and 0.05 s from the cache.

Demo data (M5). `foss_booking/demo.py`: `demo_plan` is pure (the same plan for the same week and language, unit-tested: no overlaps, only working hours, no test strings); `create_demo` and `remove_demo` need a site, are guarded to a System Manager or a Booking Manager, are idempotent, queue no mail (`frappe.flags.foss_booking_no_mail`, honoured by `notify.send.notify`), refuse a site with real bookings unless forced, keep a registry in the global defaults and delete by it. The demo writes no look of the site (no business name, colour, footer, contact address, consent, language, time zone or offered languages); the one setting it fills is an EMPTY `rental_price_list`, put back on removal (a registry of an earlier version is still put back in full). The demo language is the language of the user who creates it (the user's own setting, else the site language), not System Settings. With Webshop (`demo_rentals.py`) the three cranes get a picture (`public/images/demo/crane-*.png`, drawn from the SVG next to it; Webshop refuses an SVG product image) as a registered public File, and count in ERPNext's "Hour" in every language (a site without it counts in "Nos"): a unit name is master data in one language, so the product page (`shop.product_page`, the `product_info` Webshop prints) and the rental row of the cart translate it with `_()` (only the stock "Hour", by the rows `Hour` with the context `Rental unit` in `uk.csv` and `ru.csv`: a row without a context would also translate the stock units that ERPNext's setup wizard makes with `_()`); a demo made earlier keeps "Година" or "Час" until it is made again. Without Webshop the answer says the rental products were not created. The Desk buttons "Create demo data" and "Remove demo data" are in Booking Settings (group "Demo data"); "Create demo data" (`create_demo_data`) runs the checks at once and makes the demo in ONE background job (`create_in_background`, job id `JOB`, progress bar, the answer as the realtime event `EVENT`); `demo_status` says `running` and `demo` (finished only) for scripts that wait. One run per site at a time (a MariaDB named lock of the database); a registry still marked `building` with no run holding the lock is a half-made demo, removed and made again. The registry is written in place after its first write: `set_global` clears the whole site cache, which per record made the demo take minutes. The integration scenarios are `da` and `dr` (whole-database scan).

Dev bench notes of M4. Run `bench --site <site> clear-cache` BEFORE `install-app foss_booking` (and before `migrate` after changing a DocType file): with a warm module cache `install-app` has synced zero DocTypes (seen on the dev bench). The CSS and JS are served from `/assets/foss_booking/`: a dev bench needs the link `sites/assets/foss_booking` to `apps/foss_booking/foss_booking/public` (`bench build --app foss_booking` makes it; Press does on a release). `uninstall-app` leaves the roles `Booking Manager` and `Booking Resource` on the site (Frappe does not remove roles): delete them by hand when a throw-away site is reset. The integration scenarios `pa` to `pj` start their own `bench serve` on port 8017 of the container and need nothing else. The browser walk (Chromium, three languages, phone and desktop) is run by hand; its screenshots are not part of the repository.

Release 1 = milestones M0 to M5; payments (M6), Google (M10) and
Microsoft (M11) are later releases and need their own word. Nothing may be public while `Booking Settings.enabled` is off.

## How work is done

Every task, however small, goes through: analysis, grilling of open decisions, a written plan, an independent plan review, a
branch, a pull request reviewed on its exact head by an independent reviewer (a PR comment naming the head SHA), a green CI,
merge of that head only, and a deploy only on the owner's explicit command. Each change has tests and one real run.

## Code rules

- Tabs, line length 110 (`ruff format`, `ruff check`), Python 3.10 and up. Comments and strings in code are English.
- Every customer-visible string is a translatable string with an entry in `foss_booking/translations/uk.csv` and `foss_booking/translations/ru.csv`
  (a test checks the coverage). Customer texts carry no technical details.
- No time estimates in any document. No AI attribution or session links anywhere.
- Never override core DocTypes or whitelisted methods, with one required exception (PR6): `hooks.py` `override_whitelisted_methods` maps
  Webshop's `webshop.webshop.shopping_cart.cart.place_order` and `webshop.webshop.shopping_cart.cart.request_for_quotation` to guards in
  `foss_booking/shop.py`. Without the guard a direct `place_order` with a rental cart creates and submits a Sales Order and confirms the
  Booking with no owner approval (prototype P12). Each guard is itself decorated `@frappe.whitelist()` (otherwise Frappe answers 403 "not
  whitelisted"), refuses a cart with rental lines (`place_order`) or turns it into the rental request (`request_for_quotation`), calls the
  original for any other cart, and has an integration test of the direct POST. The `templates/includes/cart/place_order.html` override goes
  with it.
- Never store local wall-clock time without its zone (see the plan, section 2.2); no secret in logs.
- Unit tests of pure logic run without Frappe (the stub in `tests/conftest.py`); integration checks run on a site of the dev
  bench of `tasmail/erpnext-infra`.

## Tests

- Unit tier (`pytest`, no Frappe, no site): `pytest --cov` (coverage must be at least 90 percent). The modules of the booking core and of the e-mails that need a
  database (`actions`, `cells`, `erp`, `jobs`, `loader`, `service`, `tzrecheck`, `notify/send`, `notify/reminders`, `notify/purge`, `calendars/connections`, `calendars/ics_feed`, `calendars/jobs`, `calendars/actions`, `reports/data`, `reports/cards`, `reports/charts`, `reports/printing`, the report modules, `privacy/service`, `privacy/erasure`, `privacy/jobs`, `privacy/api`, `pages/service`, `pages/render`, `pages/api`, `shop`) are left out of this measure (`[tool.coverage.run] omit`) because
  the integration tier covers them; the pure parts (`errors`, `logic`, `payload`) are measured.
- Integration tier (`tests/integration/`, a real MariaDB, NOT run by the pytest CI): install the app on a throw-away site of a dev
  bench (copy the app to `apps/foss_booking`, `pip install -e apps/foss_booking --no-deps`, add it to `sites/apps.txt`,
  `bench --site <site> clear-cache` (always: with a warm module cache `install-app` syncs zero DocTypes), then
  `bench --site <site> install-app foss_booking`; the site needs ERPNext for the `Event`/Lead scenarios), then run from the `sites`
  folder of the bench:

  ```
  cd <bench>/sites && ../env/bin/python ../apps/foss_booking/tests/integration/run_all.py <site> [--only a,b,c] [--rounds N]
  ```

  It builds its own fixtures (everything is named `ZZ ...`), runs the scenarios (concurrent processes, injected errors,
  real lock waits, holds, reschedule, seats, the ERPNext link, DST days, Resource actions, the job) and removes what it made.
  The feed scenarios (`w`, `x`) start a local HTTPS server with a throw-away CA (the `openssl` command is needed); no packet leaves the container and mail only reaches the Email Queue.
  Exit code 1 means a failed check. Never run it on a site with real data: it takes the settings of Booking Settings.

## Verification of a change to the booking core

Every pull request that touches `foss_booking/booking_core/`, `foss_booking/notify/`, `foss_booking/reports/`, `foss_booking/calendars/`, `foss_booking/privacy/`, `foss_booking/pages/`, the `Booking`, `Booking Slot Cell` or `Booking Reminder Log` DocTypes, or `hooks.py` must have the
integration tier (`tests/integration/run_all.py`) run on its EXACT head, with all checks passing, and a PR comment that names the head SHA and
the result (checks passed and failed). Run it on a dev bench as above, or start the manual workflow `integration` (`workflow_dispatch`,
`.github/workflows/integration.yml`) on that head; it is not a required check. A new commit makes the earlier result stale.

The booking core's lock order is written in the docstring of `booking_core/cells.py`; a change that takes a lock must keep it.

## Website Kit integration (since PR2)

- `foss_booking/integration.py`: the hook `website_kit_partners` (declared in our `hooks.py`) gives the kit the address of the booking pages for its sitemap and `llms.txt` (`kit_contribution` returns `{label, path, indexable}`); the menu entry is a Top Bar Item (see Public pages). The kit's colour hook `foss_booking_brand_colour` is no longer read.
- `Booking Settings.on_update` puts the menu entry in line when `enabled` or `public_route` changes and clears the website cache when `enabled`, `public_route` or `allow_indexing` changes. Edits through `bench`, SQL or `db_set` do not run it: clear the website cache by hand after them (the next migrate puts the menu entry right).
- `create_lead` is switched on at the first install when ERPNext is present (`install.ensure_settings`); existing sites are not migrated.
