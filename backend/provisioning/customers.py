"""The three seeded Customers: Cognito logins, and plan and invoice data in the Accounts tables."""

from dataclasses import dataclass
from datetime import date

ACCOUNTS_TABLE = "verity-accounts"
INVOICES_TABLE = "verity-invoices"
REFUNDS_TABLE = "verity-refunds"
ESCALATIONS_TABLE = "verity-escalations"
# One row per Conversation an Escalation has closed; the Chat API refuses messages to these.
CONVERSATIONS_TABLE = "verity-conversations"
# Signs the identity assertions the Chat API issues; the data Lambdas verify with it.
IDENTITY_KEY_SECRET = "verity/identity_signing_key"

MONTHLY = {"Starter": "99.00", "Professional": "499.00"}
ANNUAL = {"Starter": "1069.20", "Professional": "5389.20"}


@dataclass(frozen=True)
class SeedCustomer:
    customer_id: str
    email: str
    description: str
    plan: str
    billing_cycle: str  # "monthly" or "annual"
    months_in: int  # whole months between the plan start and today
    overage: str | None = None  # an overage invoice amount, if the Customer has one
    phone: str = ""
    address: str = ""
    card_number: str = ""  # a test card number, so the Guardrail's masking can be seen


SEED_CUSTOMERS = (
    SeedCustomer(
        "cust-starter",
        "starter@cloudops.example",
        "Starter, monthly",
        "Starter",
        "monthly",
        5,
        phone="+1 415 555 0134",
        address="12 Mission St, San Francisco, CA 94105",
        card_number="4111 1111 1111 1111",
    ),
    SeedCustomer(
        "cust-pro-8m",
        "pro8@cloudops.example",
        "Professional, annual, 8 months in",
        "Professional",
        "annual",
        8,
        phone="+1 212 555 0172",
        address="350 5th Ave, New York, NY 10118",
        card_number="5555 5555 5555 4444",
    ),
    SeedCustomer(
        "cust-pro-13m",
        "pro13@cloudops.example",
        "Professional, annual, 13 months in, with an overage invoice",
        "Professional",
        "annual",
        13,
        overage="42.50",
        phone="+1 312 555 0198",
        address="233 S Wacker Dr, Chicago, IL 60606",
        card_number="3782 822463 10005",
    ),
)


def _months_before(today: date, months: int) -> date:
    """The first of the month, `months` before this one."""
    index = today.year * 12 + today.month - 1 - months
    return date(index // 12, index % 12 + 1, 1)


def _invoice(customer_id: str, n: int, when: date, charge_type: str, amount: str) -> dict:
    return {
        "customer_id": customer_id,
        "invoice_id": f"INV-{customer_id[5:].upper()}-{n}",
        "charge_type": charge_type,
        "amount": amount,
        "date": when.isoformat(),
    }


def seed_rows(today: date) -> tuple[list[dict], list[dict]]:
    """The Accounts and Invoices rows, with plan start dates relative to `today`."""
    accounts, invoices = [], []
    for c in SEED_CUSTOMERS:
        start = _months_before(today, c.months_in)
        price = (ANNUAL if c.billing_cycle == "annual" else MONTHLY)[c.plan]
        accounts.append(
            {
                "customer_id": c.customer_id,
                "plan": c.plan,
                "billing_cycle": c.billing_cycle,
                "plan_start_date": start.isoformat(),
                "price": price,
                "email": c.email,
                "phone": c.phone,
                "address": c.address,
                "card_number": c.card_number,
            }
        )
        if c.billing_cycle == "annual":  # charged upfront for the year
            invoices.append(_invoice(c.customer_id, 1, start, "subscription", price))
        else:  # one subscription invoice for each month on the plan
            for n in range(c.months_in + 1):
                invoices.append(
                    _invoice(
                        c.customer_id,
                        n + 1,
                        _months_before(today, c.months_in - n),
                        "subscription",
                        price,
                    )
                )
        if c.overage:
            invoices.append(
                _invoice(
                    c.customer_id,
                    sum(i["customer_id"] == c.customer_id for i in invoices) + 1,
                    _months_before(today, 2),
                    "overage",
                    c.overage,
                )
            )
    return accounts, invoices
