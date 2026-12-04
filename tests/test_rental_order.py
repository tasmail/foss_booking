"""The order of an approved rental (no site): the order line unit, the Customer name, the words of the interval."""

from strings import PACKAGE

from foss_booking.booking_core import orderlogic


def read(path):
	return (PACKAGE / path).read_text(encoding="utf-8")


def test_the_line_is_sold_in_hour_when_the_item_has_the_unit_else_in_its_stock_unit():
	assert orderlogic.line_unit("Hour", {}) == ("Hour", 1)
	assert orderlogic.line_unit("Nos", {"Hour": 0.125}) == ("Hour", 0.125)
	assert orderlogic.line_unit("Nos", {"Box": 4}) == ("Nos", 1)  # no Hour row: the hours are counted in Nos
	assert orderlogic.line_unit("Nos", None) == ("Nos", 1)


def test_a_customer_name_never_clashes_with_another_customer():
	free = lambda name: False
	assert orderlogic.customer_name(" Anna Example ", "a@x.org", free) == "Anna Example"
	taken = {"Anna Example"}
	assert orderlogic.customer_name("Anna Example", "a@x.org", taken.__contains__) == "Anna Example (a@x.org)"
	taken.add("Anna Example (a@x.org)")
	assert (
		orderlogic.customer_name("Anna Example", "a@x.org", taken.__contains__) == "Anna Example (a@x.org) 2"
	)
	taken.add("Anna Example (a@x.org) 2")
	assert (
		orderlogic.customer_name("Anna Example", "a@x.org", taken.__contains__) == "Anna Example (a@x.org) 3"
	)
	assert orderlogic.customer_name("", "a@x.org", free) == "a@x.org"
	assert orderlogic.customer_name("", "", free) == "Customer"
	assert orderlogic.customer_name("Anna", "", {"Anna"}.__contains__) == "Anna 2"


def test_the_interval_is_in_the_line_text():
	text = orderlogic.interval_text("2027-03-01 09:00", "2027-03-04 14:00", "abcd-efgh-ijkl")
	assert "2027-03-01 09:00" in text and "2027-03-04 14:00" in text and "abcd-efgh-ijkl" in text


def test_the_order_is_made_once_and_never_submitted_and_a_failure_does_not_lose_the_approval():
	order = read("booking_core/order.py")
	assert (
		"or doc.sales_order" in order and "doc.status != logic.CONFIRMED" in order
	)  # once, only when Confirmed
	assert "order.insert(ignore_permissions=True)" in order and ".submit(" not in order  # a draft
	assert '"rate": rate' in order and "doc.rate_snapshot" in order  # the stored rate, never a new lookup
	assert "erp._guarded(name, create)" in order
	core = read("booking_core/service.py")
	approve = core[core.index("def approve_booking") : core.index("# --- cancel, mark, reschedule")]
	assert approve.index("order.finalize(name)") < approve.rindex("notify.after_approve(name)")


def test_the_quantity_of_the_order_line_is_always_a_whole_number_of_hours():
	import json

	from foss_booking.rental import pricing

	for minutes in (1, 59, 60, 61, 90, 3601):
		hours = pricing.billable_hours(minutes, 1)
		assert (
			isinstance(hours, int) and hours >= 1
		)  # started hours are billed whole: no fraction can reach the order
	fields = {
		f["fieldname"]: f for f in json.loads(read("online_booking/doctype/booking/booking.json"))["fields"]
	}
	assert (
		fields["rental_billable_hours"]["fieldtype"] == "Int"
	)  # the order quantity is read from this field only


def test_a_rental_gets_its_customer_and_order_only_from_the_owner_approval():
	core = read("booking_core/service.py")
	approve = core[core.index("def approve_booking") : core.index("# --- cancel, mark, reschedule")]
	assert "order.finalize(name)" in approve
	confirm = read("booking_core/erp.py").split("def finalize_confirmation")[1].split("def _move")[0]
	assert "order." not in confirm  # a payment or an e-mail confirmation (a Guest) never makes an order
	order = read("booking_core/order.py")
	assert (
		'frappe.set_user("Administrator")' in order and "frappe.set_user(user)" in order
	)  # scoped, restored
	assert "_make_customer(lead, ignore_permissions=True)" in order


def test_erasing_the_booker_removes_the_customer_the_booking_made():
	erasure = read("privacy/erasure.py")
	assert "_erase_customers(rows, names)" in erasure
	assert erasure.index("_erase_customers(rows, names)") < erasure.index("_delete_party(rows, names)")
	assert '"created_customer"' in erasure
