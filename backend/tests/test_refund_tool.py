"""Seam 1: the Refund Lambda behind the Tool gateway, driven with the Gateway event shape.

DynamoDB and Secrets Manager are faked with moto and the Bedrock KB client is stubbed; the
identity assertions are signed here with the standard library, independently of the code under
test. "Today" is fixed so the months elapsed on a plan are deterministic.
"""

import base64
import hashlib
import hmac
import json
import time
from datetime import date
from types import SimpleNamespace

import boto3
import pytest
from botocore.stub import Stubber
from moto import mock_aws
from tools.refund import handler

KEY = "test-signing-key"
SECRET_ID = "verity/identity_signing_key"
KB_ID = "KB12345678"
TODAY = date(2026, 11, 1)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def assertion(customer: str | None = "cust-pro-8m", *, key: str = KEY, exp_in: int = 300) -> str:
    claims = {"sub": customer, "cid": "conv-1", "exp": int(time.time()) + exp_in}
    signing_input = (
        b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        + "."
        + b64(json.dumps({k: v for k, v in claims.items() if v is not None}).encode())
    )
    sig = hmac.new(key.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{b64(sig)}"


def gateway_context(tool: str = "check_eligible"):
    custom = {"bedrockAgentCoreToolName": f"refund-tools___{tool}"}
    return SimpleNamespace(client_context=SimpleNamespace(custom=custom))


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch):
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "us-east-1",
        "ACCOUNTS_TABLE": "accounts",
        "INVOICES_TABLE": "invoices",
        "REFUNDS_TABLE": "refunds",
        "IDENTITY_KEY_SECRET": SECRET_ID,
        "KB_ID": KB_ID,
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(handler, "_today", lambda: TODAY)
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
        refunds = db.create_table(
            TableName="refunds",
            KeySchema=[
                {"AttributeName": "customer_id", "KeyType": "HASH"},
                {"AttributeName": "refund_id", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "customer_id", "AttributeType": "S"},
                {"AttributeName": "refund_id", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        handler._signing_key.cache_clear()
        yield SimpleNamespace(accounts=accounts, invoices=invoices, refunds=refunds)
        handler._signing_key.cache_clear()


def add_account(aws, customer: str, **overrides):
    item = {
        "customer_id": customer,
        "plan": "Professional",
        "billing_cycle": "annual",
        "plan_start_date": "2026-03-01",  # 8 months before TODAY
        "price": "5389.20",
        **overrides,
    }
    aws.accounts.put_item(Item=item)


def check(customer: str = "cust-pro-8m", **event) -> dict:
    return handler.lambda_handler({"identity": assertion(customer), **event}, gateway_context())


def test_monthly_plan_is_never_eligible(aws):
    add_account(
        aws,
        "cust-starter",
        plan="Starter",
        billing_cycle="monthly",
        plan_start_date="2026-06-01",
        price="99.00",
    )

    result = check("cust-starter")

    assert result["eligible"] is False
    assert "monthly" in result["reason"].lower()
    assert result["months_remaining"] == 0


def test_annual_plan_8_months_in_is_eligible_for_the_4_unused_months(aws):
    add_account(aws, "cust-pro-8m")

    result = check("cust-pro-8m")

    assert result["eligible"] is True
    assert result["months_remaining"] == 4
    assert result["annual_price"] == "5389.20"
    assert result["refund_amount"] == "1796.40"  # 4 x (5389.20 / 12)


def test_annual_plan_13_months_in_is_outside_the_window(aws):
    add_account(aws, "cust-pro-13m", plan_start_date="2025-10-01")

    result = check("cust-pro-13m")

    assert result["eligible"] is False
    assert "12 months" in result["reason"]
    assert result["months_remaining"] == 0


def test_annual_plan_at_exactly_12_months_has_no_unused_months(aws):
    add_account(aws, "cust-pro-12m", plan_start_date="2025-11-01")

    result = check("cust-pro-12m")

    assert result["eligible"] is False
    assert result["months_remaining"] == 0


def test_only_full_months_count(aws):
    # Started 2026-03-15: on 2026-11-01 that is 7 full months in, not 8.
    add_account(aws, "cust-pro-8m", plan_start_date="2026-03-15")

    result = check("cust-pro-8m")

    assert result["months_remaining"] == 5


def test_overage_setup_and_addon_invoices_are_excluded_from_the_refund(aws):
    add_account(aws, "cust-pro-8m")
    for n, (kind, amount) in enumerate(
        [
            ("subscription", "5389.20"),
            ("overage", "42.50"),
            ("setup", "500.00"),
            ("add-on", "120.00"),
        ]
    ):
        aws.invoices.put_item(
            Item={
                "customer_id": "cust-pro-8m",
                "invoice_id": f"INV-{n}",
                "charge_type": kind,
                "amount": amount,
                "date": "2026-03-01",
            }
        )

    result = check("cust-pro-8m")

    assert result["eligible"] is True
    assert result["refund_amount"] == "1796.40"
    assert "overage" in result["reason"].lower()


def test_account_suspended_under_the_acceptable_use_policy_is_not_eligible(aws):
    add_account(aws, "cust-pro-8m", suspended=True)

    result = check("cust-pro-8m")

    assert result["eligible"] is False
    assert "acceptable use" in result["reason"].lower()


def test_a_customer_id_the_model_supplies_is_ignored(aws):
    add_account(aws, "cust-pro-8m")
    add_account(aws, "cust-starter", plan="Starter", billing_cycle="monthly", price="99.00")

    result = check("cust-starter", customer_id="cust-pro-8m")

    assert result["eligible"] is False


@pytest.mark.parametrize(
    "event",
    [
        pytest.param({}, id="missing"),
        pytest.param({"identity": "cust-pro-8m"}, id="not an assertion"),
        pytest.param({"identity": assertion(exp_in=-10)}, id="expired"),
        pytest.param({"identity": assertion(key="other-key")}, id="forged signature"),
    ],
)
def test_a_missing_expired_or_forged_assertion_is_refused(aws, event):
    add_account(aws, "cust-pro-8m")

    result = handler.lambda_handler(event, gateway_context())

    assert set(result) == {"error"}
    assert "cust-" not in json.dumps(result)


def test_an_unknown_customer_gets_an_error(aws):
    assert check("cust-nobody") == {"error": "no account found"}


def test_an_unknown_tool_is_refused(aws):
    result = handler.lambda_handler({"identity": assertion()}, gateway_context("drop_tables"))
    assert result == {"error": "unknown tool: drop_tables"}


# ---- refund_policy ----------------------------------------------------------------------------


def hit(text: str, uri: str, score: float = 0.5) -> dict:
    return {
        "content": {"type": "TEXT", "text": text},
        "location": {"type": "S3", "s3Location": {"uri": uri}},
        "score": score,
    }


@pytest.fixture
def bedrock(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KB_ID", KB_ID)
    client = boto3.client(
        "bedrock-agent-runtime",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    monkeypatch.setattr(handler, "_bedrock", lambda: client)
    with Stubber(client) as stubber:
        yield stubber


def test_refund_policy_returns_only_policy_documents(bedrock):
    bedrock.add_response(
        "retrieve",
        {
            "retrievalResults": [
                hit("Annual plans get pro-rated refunds.", "s3://b/kb/policy_refund.md", 0.9),
                hit("To cancel, open Settings.", "s3://b/kb/faq_cancel_subscription.md", 0.8),
                hit("Suspended accounts get none.", "s3://b/kb/policy_acceptable_use.md", 0.7),
            ]
        },
    )

    result = handler.lambda_handler(
        {"question": "can I get a refund?"}, gateway_context("refund_policy")
    )

    assert result == {
        "results": [
            {
                "text": "Annual plans get pro-rated refunds.",
                "source": "policy_refund.md",
                "score": 0.9,
            },
            {
                "text": "Suspended accounts get none.",
                "source": "policy_acceptable_use.md",
                "score": 0.7,
            },
        ]
    }


def test_refund_policy_requires_a_question(bedrock):
    result = handler.lambda_handler({"question": "  "}, gateway_context("refund_policy"))
    assert result == {"error": "question is required"}


# ---- process_refund ---------------------------------------------------------------------------


def process(customer: str | None = "cust-pro-8m", **args) -> dict:
    event = {
        "identity": assertion(customer),
        "months": 4,
        "amount": "1796.40",
        "reason": "Customer confirmed the refund",
        **args,
    }
    return handler.lambda_handler(event, gateway_context("process_refund"))


def test_an_eligible_customer_confirming_gets_a_refund_recorded(aws):
    add_account(aws, "cust-pro-8m")

    result = process()

    assert result["refund_id"].startswith("RF-")
    assert result["amount"] == "1796.40"
    assert "5-10 business days" in result["expected_timing"]
    rows = aws.refunds.scan()["Items"]
    assert len(rows) == 1
    assert rows[0]["customer_id"] == "cust-pro-8m"
    assert rows[0]["refund_id"] == result["refund_id"]
    assert rows[0]["months"] == 4
    assert rows[0]["amount"] == "1796.40"
    assert rows[0]["reason"] == "Customer confirmed the refund"


def test_a_wrong_amount_is_refused_and_nothing_is_written(aws):
    add_account(aws, "cust-pro-8m")

    result = process(amount="5389.20")

    assert set(result) == {"error"}
    assert "1796.40" in result["error"]
    assert aws.refunds.scan()["Items"] == []


def test_months_that_differ_from_the_unused_months_are_refused(aws):
    add_account(aws, "cust-pro-8m")

    result = process(months=12, amount="5389.20")  # self-consistent, but not the unused months

    assert set(result) == {"error"}
    assert aws.refunds.scan()["Items"] == []


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"billing_cycle": "monthly", "price": "499.00"}, id="monthly plan"),
        pytest.param({"plan_start_date": "2025-10-01"}, id="outside the window"),
        pytest.param({"suspended": True}, id="suspended"),
    ],
)
def test_an_ineligible_customer_is_refused_and_nothing_is_written(aws, overrides):
    add_account(aws, "cust-pro-8m", **overrides)

    result = process()

    assert set(result) == {"error"}
    assert aws.refunds.scan()["Items"] == []


@pytest.mark.parametrize(
    "event",
    [
        pytest.param({"identity": None}, id="missing"),
        pytest.param({"identity": "cust-pro-8m"}, id="not an assertion"),
        pytest.param({"identity": assertion(exp_in=-10)}, id="expired"),
        pytest.param({"identity": assertion(key="other-key")}, id="forged signature"),
    ],
)
def test_a_bad_assertion_is_refused_and_nothing_is_written(aws, event):
    add_account(aws, "cust-pro-8m")
    args = {"months": 4, "amount": "1796.40", "reason": "Customer confirmed the refund", **event}

    result = handler.lambda_handler(args, gateway_context("process_refund"))

    assert set(result) == {"error"}
    assert aws.refunds.scan()["Items"] == []


def test_a_refund_without_a_reason_is_refused(aws):
    add_account(aws, "cust-pro-8m")

    result = process(reason="  ")

    assert set(result) == {"error"}
    assert aws.refunds.scan()["Items"] == []


def test_a_second_refund_for_the_same_customer_is_refused(aws):
    add_account(aws, "cust-pro-8m")
    process()

    result = process()

    assert set(result) == {"error"}
    assert len(aws.refunds.scan()["Items"]) == 1
