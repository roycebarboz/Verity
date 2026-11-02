"""Layer 1: the Accounts, Invoices, Refunds, Escalations and Conversations tables, the seeded Customers' data and the
identity key.

    python -m provisioning.l1_accounts up|down

Plan start dates are set relative to today, so re-running re-bases "8 months in". The identity
key signs the assertions the Chat API issues and is generated once, never overwritten.
"""

import secrets as pysecrets
import sys
from datetime import date

import boto3

from provisioning.common import Step, region, run_create, run_teardown
from provisioning.customers import (
    ACCOUNTS_TABLE,
    CONVERSATIONS_TABLE,
    ESCALATIONS_TABLE,
    IDENTITY_KEY_SECRET,
    INVOICES_TABLE,
    REFUNDS_TABLE,
    seed_rows,
)
from provisioning.l2_inference import delete_secret, secret_exists

TABLES = {
    ACCOUNTS_TABLE: [("customer_id", "HASH")],
    INVOICES_TABLE: [("customer_id", "HASH"), ("invoice_id", "RANGE")],
    REFUNDS_TABLE: [("customer_id", "HASH"), ("refund_id", "RANGE")],
    ESCALATIONS_TABLE: [("customer_id", "HASH"), ("escalation_id", "RANGE")],
    CONVERSATIONS_TABLE: [("customer_id", "HASH"), ("conversation_id", "RANGE")],
}


class AccountsLayer:
    def __init__(self, dynamodb=None, secrets=None):
        reg = region()
        self.db = dynamodb or boto3.client("dynamodb", region_name=reg)
        self.resource = boto3.resource("dynamodb", region_name=reg)
        self.secrets = secrets or boto3.client("secretsmanager", region_name=reg)

    def create_tables(self) -> None:
        for name, keys in TABLES.items():
            try:
                self.db.create_table(
                    TableName=name,
                    KeySchema=[{"AttributeName": k, "KeyType": t} for k, t in keys],
                    AttributeDefinitions=[
                        {"AttributeName": k, "AttributeType": "S"} for k, _ in keys
                    ],
                    BillingMode="PAY_PER_REQUEST",
                )
            except self.db.exceptions.ResourceInUseException:
                pass
        for name in TABLES:
            self.db.get_waiter("table_exists").wait(TableName=name)

    def delete_tables(self) -> None:
        for name in TABLES:
            try:
                self.db.delete_table(TableName=name)
            except self.db.exceptions.ResourceNotFoundException:
                pass
        for name in TABLES:
            self.db.get_waiter("table_not_exists").wait(TableName=name)

    def seed(self) -> None:
        accounts, invoices = seed_rows(date.today())
        for table, rows in ((ACCOUNTS_TABLE, accounts), (INVOICES_TABLE, invoices)):
            with self.resource.Table(table).batch_writer() as batch:
                for row in rows:
                    batch.put_item(Item=row)

    def create_identity_key(self) -> None:
        if not secret_exists(self.secrets, IDENTITY_KEY_SECRET):
            self.secrets.create_secret(
                Name=IDENTITY_KEY_SECRET, SecretString=pysecrets.token_urlsafe(48)
            )

    def steps(self) -> list[Step]:
        return [
            Step("tables", self.create_tables, self.delete_tables),
            # the tables go with their rows
            Step("seed data", self.seed, lambda: None),
            Step(
                "identity key",
                self.create_identity_key,
                lambda: delete_secret(self.secrets, IDENTITY_KEY_SECRET),
            ),
        ]


def up() -> None:
    run_create(AccountsLayer().steps())


def down() -> None:
    run_teardown(AccountsLayer().steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l1_accounts up|down")
    {"up": up, "down": down}[action]()
