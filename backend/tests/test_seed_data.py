"""The seeded Customers' plans and invoices, as the Accounts and Invoices tables hold them."""

from datetime import date

from provisioning.customers import seed_rows

TODAY = date(2026, 11, 1)


def test_the_three_customers_have_the_plans_the_refund_rules_need():
    accounts, _ = seed_rows(TODAY)
    by_id = {a["customer_id"]: a for a in accounts}

    assert {k: (a["plan"], a["billing_cycle"], a["plan_start_date"]) for k, a in by_id.items()} == {
        "cust-starter": ("Starter", "monthly", "2026-06-01"),
        "cust-pro-8m": ("Professional", "annual", "2026-03-01"),
        "cust-pro-13m": ("Professional", "annual", "2025-10-01"),
    }
    assert by_id["cust-pro-8m"]["price"] == "5389.20"


def test_every_invoice_has_a_charge_type_and_the_oldest_customer_has_an_overage():
    _, invoices = seed_rows(TODAY)

    assert all(i["charge_type"] in {"subscription", "overage", "setup", "add-on"} for i in invoices)
    ids = [(i["customer_id"], i["invoice_id"]) for i in invoices]
    assert len(ids) == len(set(ids))
    overages = [i for i in invoices if i["charge_type"] == "overage"]
    assert [i["customer_id"] for i in overages] == ["cust-pro-13m"]


def test_every_customer_has_contact_details_for_the_guardrail_to_mask():
    accounts, _ = seed_rows(TODAY)

    for a in accounts:
        assert all(a[k] for k in ("email", "phone", "address", "card_number")), a["customer_id"]
