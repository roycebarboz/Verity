"""Refund tool Lambda behind the Tool gateway: `refund_policy`, `check_eligible` and
`process_refund`.

The Gateway passes the tool arguments as the event and names the tool in the client context.
The Customer comes only from the signed `identity` assertion. The rules are those of
data/kb/policy_refund.md.
"""

import os
import uuid
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import cache
from posixpath import basename

import boto3
from boto3.dynamodb.conditions import Key

from tools.identity import InvalidIdentity, verify

TERM_MONTHS = 12
POLICY_PREFIX = "policy_"
POLICY_CANDIDATES = 25  # retrieve is not filterable by document, so over-fetch then filter
TOP_K = 5
EXPECTED_TIMING = "Refunds are issued to the original payment method within 5-10 business days."
EXCLUDED = "Overage, setup and add-on charges are never refunded."


@cache
def _signing_key() -> str:
    secrets = boto3.client("secretsmanager")
    return secrets.get_secret_value(SecretId=os.environ["IDENTITY_KEY_SECRET"])["SecretString"]


@cache
def _bedrock():
    return boto3.client("bedrock-agent-runtime")


def _today() -> date:
    return datetime.now(UTC).date()


def _tool_name(context) -> str:
    # The Gateway prefixes the tool with its target name: `<target>___<tool>`.
    return context.client_context.custom["bedrockAgentCoreToolName"].split("___")[-1]


def _full_months_between(start: date, today: date) -> int:
    months = (today.year - start.year) * 12 + today.month - start.month
    return months - (today.day < start.day)


def _money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def refund_policy(question: str) -> dict:
    response = _bedrock().retrieve(
        knowledgeBaseId=os.environ["KB_ID"],
        retrievalQuery={"text": question},
        retrievalConfiguration={
            "vectorSearchConfiguration": {"numberOfResults": POLICY_CANDIDATES}
        },
    )
    results = [
        {
            "text": r["content"]["text"],
            "source": basename(r["location"]["s3Location"]["uri"]),
            "score": r["score"],
        }
        for r in response["retrievalResults"]
    ]
    return {"results": [r for r in results if r["source"].startswith(POLICY_PREFIX)][:TOP_K]}


def check_eligible(customer_id: str) -> dict:
    db = boto3.resource("dynamodb")
    item = db.Table(os.environ["ACCOUNTS_TABLE"]).get_item(Key={"customer_id": customer_id})
    if "Item" not in item:
        return {"error": "no account found"}
    account = item["Item"]
    annual_price = account["price"]

    def verdict(eligible: bool, reason: str, months_remaining: int = 0) -> dict:
        result = {
            "eligible": eligible,
            "reason": reason,
            "months_remaining": months_remaining,
            "annual_price": annual_price,
        }
        if eligible:
            monthly_rate = Decimal(annual_price) / TERM_MONTHS
            result["refund_amount"] = _money(months_remaining * monthly_rate)
        return result

    if account["billing_cycle"] != "annual":
        return verdict(False, "Monthly plans are never refunded once a billing cycle has begun.")
    if account.get("suspended"):
        return verdict(
            False,
            "Charges on accounts suspended for violating the acceptable use policy "
            "are not refundable.",
        )
    elapsed = _full_months_between(date.fromisoformat(account["plan_start_date"]), _today())
    if elapsed >= TERM_MONTHS:
        return verdict(
            False,
            f"The annual plan started {elapsed} months ago; refunds must be requested within "
            f"{TERM_MONTHS} months of the start date and only cover unused full months.",
        )
    remaining = TERM_MONTHS - elapsed
    return verdict(
        True,
        f"Annual plan {elapsed} months in, within the {TERM_MONTHS}-month window: "
        f"{remaining} unused full months are refundable at the annual price divided by "
        f"{TERM_MONTHS}. {EXCLUDED}",
        remaining,
    )


def process_refund(customer_id: str, months, amount, reason) -> dict:
    """Records a Refund only if the Customer is eligible and the figures are exactly right."""
    verdict = check_eligible(customer_id)
    if "error" in verdict:
        return verdict
    if not verdict["eligible"]:
        return {"error": f"not eligible for a refund: {verdict['reason']}"}
    if not isinstance(reason, str) or not reason.strip():
        return {"error": "reason is required"}
    expected = verdict["refund_amount"]
    try:
        amount_matches = Decimal(str(amount)) == Decimal(expected)
    except InvalidOperation:
        amount_matches = False
    if isinstance(months, bool) or months != verdict["months_remaining"] or not amount_matches:
        return {
            "error": f"the refund must be {verdict['months_remaining']} months for {expected}; "
            "nothing was recorded"
        }
    table = boto3.resource("dynamodb").Table(os.environ["REFUNDS_TABLE"])
    if table.query(KeyConditionExpression=Key("customer_id").eq(customer_id), Limit=1)["Items"]:
        return {"error": "a refund has already been recorded for this Customer"}
    refund_id = f"RF-{uuid.uuid4().hex[:8].upper()}"
    table.put_item(
        Item={
            "customer_id": customer_id,
            "refund_id": refund_id,
            "months": months,
            "amount": expected,
            "reason": reason.strip(),
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    return {
        "refund_id": refund_id,
        "amount": expected,
        "expected_timing": EXPECTED_TIMING,
    }


def lambda_handler(event, context):
    tool = _tool_name(context)
    if tool == "refund_policy":
        question = (event.get("question") or "").strip()
        if not question:
            return {"error": "question is required"}
        return refund_policy(question)
    if tool not in ("check_eligible", "process_refund"):
        return {"error": f"unknown tool: {tool}"}
    try:
        customer_id = verify(event.get("identity"), _signing_key())
    except InvalidIdentity as e:
        return {"error": str(e)}
    if tool == "check_eligible":
        return check_eligible(customer_id)
    return process_refund(
        customer_id, event.get("months"), event.get("amount"), event.get("reason")
    )
