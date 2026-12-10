"""Seam 1: the Escalation Lambda behind the Tool gateway, driven with the Gateway event shape.

DynamoDB and Secrets Manager are faked with moto and the Bedrock KB client is stubbed; the
identity assertions are signed here with the standard library, independently of the code under
test.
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
from tools.escalation import handler

KEY = "test-signing-key"
SECRET_ID = "verity/identity_signing_key"
CONVERSATION = "6f1c2a9e-3b7d-4c55-9a10-0e2f4d8b7c11"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def assertion(
    customer: str = "cust-starter", conversation: str | None = CONVERSATION, *, key: str = KEY
) -> str:
    claims = {"sub": customer, "cid": conversation, "exp": int(time.time()) + 300}
    signing_input = (
        b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        + "."
        + b64(json.dumps({k: v for k, v in claims.items() if v is not None}).encode())
    )
    sig = hmac.new(key.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{b64(sig)}"


def gateway_context(tool: str):
    custom = {"bedrockAgentCoreToolName": f"escalation-tools___{tool}"}
    return SimpleNamespace(client_context=SimpleNamespace(custom=custom))


def two_key_table(db, name: str, range_key: str):
    return db.create_table(
        TableName=name,
        KeySchema=[
            {"AttributeName": "customer_id", "KeyType": "HASH"},
            {"AttributeName": range_key, "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "customer_id", "AttributeType": "S"},
            {"AttributeName": range_key, "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch):
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "us-east-1",
        "ESCALATIONS_TABLE": "escalations",
        "CONVERSATIONS_TABLE": "conversations",
        "IDENTITY_KEY_SECRET": SECRET_ID,
        "KB_ID": "KB12345678",
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        boto3.client("secretsmanager").create_secret(Name=SECRET_ID, SecretString=KEY)
        db = boto3.resource("dynamodb")
        escalations = two_key_table(db, "escalations", "escalation_id")
        conversations = two_key_table(db, "conversations", "conversation_id")
        handler._signing_key.cache_clear()
        yield SimpleNamespace(escalations=escalations, conversations=conversations)
        handler._signing_key.cache_clear()


def open_escalation(identity: str | None = None, **args) -> dict:
    event = {
        "identity": assertion() if identity is None else identity,
        "route": "outage_communication",
        "summary": "Production cluster down for two hours; Customer wants an update.",
        **args,
    }
    return handler.lambda_handler(event, gateway_context("open_escalation"))


def test_open_escalation_records_it_and_closes_the_conversation(aws):
    result = open_escalation()

    assert result["escalation_id"].startswith("ES-")
    [record] = aws.escalations.scan()["Items"]
    assert record["escalation_id"] == result["escalation_id"]
    assert record["customer_id"] == "cust-starter"
    assert record["conversation_id"] == CONVERSATION
    assert record["route"] == "outage_communication"
    assert record["summary"].startswith("Production cluster down")
    closed = aws.conversations.get_item(
        Key={"customer_id": "cust-starter", "conversation_id": CONVERSATION}
    )["Item"]
    assert closed["closed"] is True


@pytest.mark.parametrize(
    "route", ["tier2", "engineering", "legal_compliance", "outage_communication", "vip"]
)
def test_each_of_the_five_routes_is_accepted(aws, route):
    assert "escalation_id" in open_escalation(route=route)


def test_an_unknown_route_is_refused_with_nothing_written(aws):
    result = open_escalation(route="ceo")

    assert "error" in result
    assert aws.escalations.scan()["Items"] == []
    assert aws.conversations.scan()["Items"] == []


def test_a_blank_summary_is_refused_with_nothing_written(aws):
    result = open_escalation(summary="  ")

    assert "error" in result
    assert aws.escalations.scan()["Items"] == []


@pytest.mark.parametrize(
    "identity",
    [None, "forged.token.here", assertion(key="wrong-key"), assertion(conversation=None)],
)
def test_a_bad_assertion_is_refused_with_nothing_written(aws, identity):
    result = handler.lambda_handler(
        {"identity": identity, "route": "tier2", "summary": "x"},
        gateway_context("open_escalation"),
    )

    assert "error" in result
    assert aws.escalations.scan()["Items"] == []
    assert aws.conversations.scan()["Items"] == []


def test_a_conversation_is_escalated_only_once(aws):
    open_escalation()
    again = open_escalation(route="vip")

    assert "error" in again
    assert len(aws.escalations.scan()["Items"]) == 1
