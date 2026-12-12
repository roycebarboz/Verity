"""Escalation tool Lambda behind the Tool gateway: `escalation_guides` and
`open_escalation(identity, route, summary)`.

The Gateway passes the tool arguments as the event and names the tool in the client context.
The Customer and the Conversation come only from the signed `identity` assertion. Opening an
Escalation records it and marks the Conversation closed, which the Chat API then enforces.
"""

import os
import uuid
from datetime import UTC, datetime
from functools import cache
from posixpath import basename

import boto3
from botocore.exceptions import ClientError

from tools.identity import InvalidIdentity, claims_of

ROUTES = ("tier2", "engineering", "legal_compliance", "outage_communication", "vip")
GUIDE_PREFIX = "escalation_"
GUIDE_CANDIDATES = 25  # retrieve is not filterable by document, so over-fetch then filter
TOP_K = 5
FOLLOW_UP = "A member of the CloudOps team will follow up with you."


@cache
def _signing_key() -> str:
    secrets = boto3.client("secretsmanager")
    return secrets.get_secret_value(SecretId=os.environ["IDENTITY_KEY_SECRET"])["SecretString"]


@cache
def _bedrock():
    return boto3.client("bedrock-agent-runtime")


def _tool_name(context) -> str:
    # The Gateway prefixes the tool with its target name: `<target>___<tool>`.
    return context.client_context.custom["bedrockAgentCoreToolName"].split("___")[-1]


def escalation_guides(question: str) -> dict:
    response = _bedrock().retrieve(
        knowledgeBaseId=os.environ["KB_ID"],
        retrievalQuery={"text": question},
        retrievalConfiguration={
            "vectorSearchConfiguration": {"numberOfResults": GUIDE_CANDIDATES}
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
    return {"results": [r for r in results if r["source"].startswith(GUIDE_PREFIX)][:TOP_K]}


def open_escalation(customer_id: str, conversation_id: str, route, summary) -> dict:
    if route not in ROUTES:
        return {"error": f"route must be one of: {', '.join(ROUTES)}"}
    if not isinstance(summary, str) or not summary.strip():
        return {"error": "summary is required"}
    db = boto3.resource("dynamodb")
    now = datetime.now(UTC).isoformat()
    escalation_id = f"ES-{uuid.uuid4().hex[:8].upper()}"
    try:
        # One transaction: the Escalation and the closed flag land together or not at all, and
        # a second Escalation of the same Conversation fails the condition.
        db.meta.client.transact_write_items(
            TransactItems=[
                {
                    "Put": {
                        "TableName": os.environ["CONVERSATIONS_TABLE"],
                        "Item": {
                            "customer_id": customer_id,
                            "conversation_id": conversation_id,
                            "closed": True,
                            "closed_at": now,
                        },
                        "ConditionExpression": "attribute_not_exists(conversation_id)",
                    }
                },
                {
                    "Put": {
                        "TableName": os.environ["ESCALATIONS_TABLE"],
                        "Item": {
                            "customer_id": customer_id,
                            "escalation_id": escalation_id,
                            "conversation_id": conversation_id,
                            "route": route,
                            "summary": summary.strip(),
                            "created_at": now,
                        },
                    }
                },
            ]
        )
    except ClientError as e:
        if e.response["Error"]["Code"] == "TransactionCanceledException":
            return {"error": "this Conversation has already been escalated"}
        raise
    return {"escalation_id": escalation_id, "route": route, "next_step": FOLLOW_UP}


def lambda_handler(event, context):
    tool = _tool_name(context)
    if tool == "escalation_guides":
        question = (event.get("question") or "").strip()
        if not question:
            return {"error": "question is required"}
        return escalation_guides(question)
    if tool != "open_escalation":
        return {"error": f"unknown tool: {tool}"}
    try:
        claims = claims_of(event.get("identity"), _signing_key())
    except InvalidIdentity as e:
        return {"error": str(e)}
    conversation_id = claims.get("cid")
    if not isinstance(conversation_id, str) or not conversation_id:
        return {"error": "identity assertion names no Conversation"}
    return open_escalation(claims["sub"], conversation_id, event.get("route"), event.get("summary"))
