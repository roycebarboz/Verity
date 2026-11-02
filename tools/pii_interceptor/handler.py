"""Response interceptor on the Tool gateway: masks PII in tool results before any model reads them.

The Gateway invokes this with the tool's response. Each text part of a `tools/call` result goes
through a Bedrock Guardrail whose PII policy anonymizes emails, phone numbers, addresses, card
and bank account numbers and similar identifiers. Anything else passes through unchanged. If
the Guardrail can't be reached the result is withheld, so unmasked data never gets through.
"""

import os
from functools import cache

import boto3

WITHHELD = "This result was withheld because personal details could not be checked."


@cache
def _client():
    return boto3.client("bedrock-runtime")


def _mask(text: str) -> str:
    result = _client().apply_guardrail(
        guardrailIdentifier=os.environ["GUARDRAIL_ID"],
        guardrailVersion=os.environ["GUARDRAIL_VERSION"],
        source="OUTPUT",
        content=[{"text": {"text": text}}],
    )
    outputs = result.get("outputs")
    return outputs[0]["text"] if result["action"] == "GUARDRAIL_INTERVENED" and outputs else text


def _screen(result: dict) -> dict:
    try:
        content = [
            {**part, "text": _mask(part["text"])} if part.get("type") == "text" else part
            for part in result.get("content", [])
        ]
    except Exception:  # fail closed: any Guardrail failure withholds the result
        return {"content": [{"type": "text", "text": WITHHELD}], "isError": True}
    return {**result, "content": content}


def lambda_handler(event, context):
    mcp = event["mcp"]
    response = mcp["gatewayResponse"]
    body = response["body"]
    request = mcp.get("gatewayRequest", {}).get("body")
    is_tool_result = (
        isinstance(request, dict)
        and request.get("method") == "tools/call"
        and isinstance(body, dict)
        and isinstance(body.get("result"), dict)
    )
    if is_tool_result:
        body = {**body, "result": _screen(body["result"])}
    transformed = {k: v for k, v in response.items() if k != "isStreamingResponse"}
    return {
        "interceptorOutputVersion": "1.0",
        "mcp": {"transformedGatewayResponse": {**transformed, "body": body}},
    }
