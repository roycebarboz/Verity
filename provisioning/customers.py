"""The three seeded Customers: Cognito logins now, plan and invoice data in the Accounts tables."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SeedCustomer:
    customer_id: str
    email: str
    description: str


SEED_CUSTOMERS = (
    SeedCustomer("cust-starter", "starter@cloudops.example", "Starter, monthly"),
    SeedCustomer(
        "cust-pro-8m", "pro8@cloudops.example", "Professional, annual, 8 months in"
    ),
    SeedCustomer(
        "cust-pro-13m",
        "pro13@cloudops.example",
        "Professional, annual, 13 months in, with an overage invoice",
    ),
)
