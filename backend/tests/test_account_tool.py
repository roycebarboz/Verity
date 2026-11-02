"""Seam 1: the Account Lambda behind the Tool gateway, driven with the Gateway event shape.

DynamoDB and Secrets Manager are faked with moto; the identity assertions are signed here with
the standard library, independently of the code under test.
"""

import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws
from tools.account import handler

KEY = "test-signing-key"
SECRET_ID = "verity/identity_signing_key"
CONVERSATION = "6f1c2a9e-3b7d-4c55-9a10-0e2f4d8b7c11"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def assertion(
    customer: str | None = "cust-starter",
    *,
    key: str = KEY,
    exp_in: int = 300,
    conversation: str | None = CONVERSATION,
) -> str:
    claims = {"sub": customer, "cid": conversation, "iat": int(time.time())}
    claims["exp"] = int(time.time()) + exp_in
    signing_input = (
        b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        + "."
        + b64(json.dumps({k: v for k, v in claims.items() if v is not None}).encode())
    )
    sig = hmac.new(key.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{b64(sig)}"


def gateway_context(tool: str = "check_account_details"):
    custom = {"bedrockAgentCoreToolName": f"account-tools___{tool}"}
    return SimpleNamespace(client_context=SimpleNamespace(custom=custom))


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch):
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "us-east-1",
        "ACCOUNTS_TABLE": "accounts",
        "INVOICES_TABLE": "invoices",
        "IDENTITY_KEY_SECRET": SECRET_ID,
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        boto3.client("secretsmanager").create_secret(Name=SECRET_ID, SecretString=KEY)
        db = boto3.resource("dynamodb")
        accounts = db.create_table(
            TableName="accounts",
            KeySchema=[{"AttributeName": "customer_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "customer_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        invoices = db.create_table(
            TableName="invoices",
            KeySchema=[
                {"AttributeName": "customer_id", "KeyType": "HASH"},
                {"AttributeName": "invoice_id", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "customer_id", "AttributeType": "S"},
                {"AttributeName": "invoice_id", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        handler._signing_key.cache_clear()
        yield SimpleNamespace(accounts=accounts, invoices=invoices)
        handler._signing_key.cache_clear()


def seed(aws, customer: str, plan: str, price: str, invoices: list[tuple[str, str, str]]):
    aws.accounts.put_item(
        Item={
            "customer_id": customer,
            "plan": plan,
            "billing_cycle": "annual" if plan == "Professional" else "monthly",
            "plan_start_date": "2026-03-01",
            "price": price,
            "email": f"{customer}@cloudops.example",
            "phone": "+1 415 555 0134",
            "address": "12 Mission St, San Francisco, CA 94105",
            "card_number": "4111 1111 1111 1111",
        }
    )
    for invoice_id, charge_type, amount in invoices:
        aws.invoices.put_item(
            Item={
                "customer_id": customer,
                "invoice_id": invoice_id,
                "charge_type": charge_type,
                "amount": amount,
                "date": "2026-03-01",
            }
        )


@pytest.fixture
def seeded(aws):
    seed(aws, "cust-starter", "Starter", "99.00", [("INV-S-1", "subscription", "99.00")])
    seed(
        aws,
        "cust-pro",
        "Professional",
        "5389.20",
        [("INV-P-1", "subscription", "5389.20"), ("INV-P-2", "overage", "42.50")],
    )
    return aws


def test_returns_the_asserted_customers_plan_and_invoices(seeded):
    result = handler.lambda_handler({"identity": assertion("cust-pro")}, gateway_context())

    assert result == {
        "customer_id": "cust-pro",
        "plan": "Professional",
        "billing_cycle": "annual",
        "plan_start_date": "2026-03-01",
        "price": "5389.20",
        "email": "cust-pro@cloudops.example",
        "phone": "+1 415 555 0134",
        "address": "12 Mission St, San Francisco, CA 94105",
        "card_number": "4111 1111 1111 1111",
        "invoices": [
            {
                "invoice_id": "INV-P-1",
                "charge_type": "subscription",
                "amount": "5389.20",
                "date": "2026-03-01",
            },
            {
                "invoice_id": "INV-P-2",
                "charge_type": "overage",
                "amount": "42.50",
                "date": "2026-03-01",
            },
        ],
    }


def test_a_customer_id_the_model_supplies_is_ignored(seeded):
    event = {"identity": assertion("cust-starter"), "customer_id": "cust-pro"}
    result = handler.lambda_handler(event, gateway_context())
    assert result["customer_id"] == "cust-starter"
    assert result["plan"] == "Starter"


@pytest.mark.parametrize(
    "event",
    [
        pytest.param({}, id="missing"),
        pytest.param({"identity": ""}, id="empty"),
        pytest.param({"identity": "cust-pro"}, id="not an assertion"),
        pytest.param({"identity": assertion("cust-pro", exp_in=-10)}, id="expired"),
        pytest.param({"identity": assertion("cust-pro", key="other-key")}, id="forged signature"),
        pytest.param({"identity": assertion(None)}, id="no customer"),
    ],
)
def test_a_missing_expired_or_forged_assertion_is_refused(seeded, event):
    result = handler.lambda_handler(event, gateway_context())
    assert set(result) == {"error"}
    assert "cust-" not in json.dumps(result)


def test_a_payload_swapped_under_a_valid_signature_is_refused(seeded):
    head, _, sig = assertion("cust-starter").split(".")
    forged_payload = b64(json.dumps({"sub": "cust-pro", "exp": int(time.time()) + 300}).encode())
    forged = f"{head}.{forged_payload}.{sig}"
    result = handler.lambda_handler({"identity": forged}, gateway_context())
    assert set(result) == {"error"}


def test_an_unknown_customer_gets_an_error_not_someone_elses_data(seeded):
    result = handler.lambda_handler({"identity": assertion("cust-nobody")}, gateway_context())
    assert result == {"error": "no account found"}


def test_an_unknown_tool_is_refused(seeded):
    result = handler.lambda_handler({"identity": assertion()}, gateway_context("drop_tables"))
    assert result == {"error": "unknown tool: drop_tables"}
