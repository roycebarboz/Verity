"""Account tool Lambda behind the Tool gateway: `check_account_details(identity)`.

Contact details come back as stored; the gateway's response interceptor masks them.

The Gateway passes the tool arguments as the event and names the tool in the client context.
The Customer comes only from the signed `identity` assertion.
"""

import os
from functools import cache

import boto3
from boto3.dynamodb.conditions import Key

from tools.identity import InvalidIdentity, verify

INVOICE_FIELDS = ("invoice_id", "charge_type", "amount", "date")
ACCOUNT_FIELDS = (
    "customer_id",
    "plan",
    "billing_cycle",
    "plan_start_date",
    "price",
    "email",
    "phone",
    "address",
    "card_number",
)


@cache
def _signing_key() -> str:
    secrets = boto3.client("secretsmanager")
    return secrets.get_secret_value(SecretId=os.environ["IDENTITY_KEY_SECRET"])["SecretString"]


def _tool_name(context) -> str:
    # The Gateway prefixes the tool with its target name: `<target>___<tool>`.
    return context.client_context.custom["bedrockAgentCoreToolName"].split("___")[-1]


def check_account_details(customer_id: str) -> dict:
    db = boto3.resource("dynamodb")
    account = db.Table(os.environ["ACCOUNTS_TABLE"]).get_item(Key={"customer_id": customer_id})
    if "Item" not in account:
        return {"error": "no account found"}
    invoices = db.Table(os.environ["INVOICES_TABLE"]).query(
        KeyConditionExpression=Key("customer_id").eq(customer_id)
    )["Items"]
    return {
        **{k: account["Item"][k] for k in ACCOUNT_FIELDS},
        "invoices": [{k: i[k] for k in INVOICE_FIELDS} for i in invoices],
    }


def lambda_handler(event, context):
    tool = _tool_name(context)
    if tool != "check_account_details":
        return {"error": f"unknown tool: {tool}"}
    try:
        customer_id = verify(event.get("identity"), _signing_key())
    except InvalidIdentity as e:
        return {"error": str(e)}
    return check_account_details(customer_id)
