"""Registry Lambda behind the Harness gateway: `search_agents` and `invoke_agent`.

The Gateway passes the tool arguments as the event and names the tool in the client context.
The Customer's identity assertion never passes through the model: the Chat API sends it as
baggage on the Harness request, the Gateway propagates that header here, and `invoke_agent`
hands it to the specialist as A2A message metadata.
"""

import json
import os
import uuid
from functools import cache
from urllib.parse import unquote

import boto3
from botocore.exceptions import ClientError


@cache
def _registry():
    return boto3.client("agent-registry")


@cache
def _runtime():
    return boto3.client("bedrock-agentcore")


def _tool_name(context) -> str:
    # The Gateway prefixes the tool with its target name: `<target>___<tool>`.
    return context.client_context.custom["bedrockAgentCoreToolName"].split("___")[-1]


def _runtime_arn(record: dict) -> str:
    """The Runtime ARN is encoded in the URL of the agent card the Knowledge agent registered."""
    card = json.loads(record.get("descriptors", {}).get("a2aAgentCard", {}).get("data") or "{}")
    url = card.get("url", "")
    if "/runtimes/" not in url:
        return ""
    return unquote(url.split("/runtimes/")[1].split("/invocations")[0])


def _propagated(context) -> dict:
    return context.client_context.custom.get("bedrockAgentCorePropagatedHeaders") or {}


def _trace_context(context) -> dict:
    """The Harness's W3C trace context, passed on so the specialist's spans join its trace.

    The Runtime hands the container only an X-Ray header whose parent is its own span, which
    Datadog never sees, so the Harness's traceparent also rides in baggage as `verity.parent`,
    with its session as `verity.session` so both halves share one LLM Observability session.
    Nothing else from the Harness's baggage (the identity above all) is passed on.
    """
    headers = _propagated(context)
    names = {"traceparent": "traceParent", "tracestate": "traceState"}
    params = {param: headers[header] for header, param in names.items() if headers.get(header)}
    if "traceParent" in params:
        baggage = f"verity.parent={params['traceParent']}"
        session = _baggage_entry(context, "session.id")
        if session:
            baggage += f",verity.session={session}"
        params["baggage"] = baggage
    return params


def _baggage_entry(context, name: str) -> str | None:
    for entry in (_propagated(context).get("baggage") or "").split(","):
        key, _, value = entry.strip().partition("=")
        if key == name and value:
            return value
    return None


def _identity(context) -> str | None:
    """The identity assertion the Chat API attached to the request, if any."""
    return _baggage_entry(context, "identity")


def search_agents(search_query: str) -> dict:
    response = _registry().search_discoverable_registry_records(
        registryIds=[os.environ["REGISTRY_ID"]], searchQuery=search_query
    )
    agents = [
        {
            "name": r["name"],
            "description": r.get("description", ""),
            "agentRuntimeArn": _runtime_arn(r),
        }
        for r in response["registryRecords"]
    ]
    return {"status": "success", "agents": agents, "count": len(agents)}


def _answer_text(body: str) -> str:
    result = json.loads(body).get("result", {})
    return "\n".join(
        part["text"]
        for artifact in result.get("artifacts", [])
        for part in artifact.get("parts", [])
        if part.get("kind") == "text"
    )


def invoke_agent(
    agent_runtime_arn: str,
    message: str,
    identity: str | None = None,
    trace_context: dict | None = None,
) -> dict:
    a2a_message = {
        "messageId": str(uuid.uuid4()),
        "role": "user",
        "parts": [{"kind": "text", "text": message}],
    }
    if identity:
        a2a_message["metadata"] = {"identity": identity}
    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "message/send",
        "params": {"message": a2a_message},
    }
    try:
        response = _runtime().invoke_agent_runtime(
            agentRuntimeArn=agent_runtime_arn,
            qualifier="DEFAULT",
            payload=json.dumps(payload),
            contentType="application/json",
            **(trace_context or {}),
        )
        text = _answer_text(response["response"].read().decode("utf-8"))
    except (ClientError, ValueError) as e:
        return {"status": "error", "message": str(e)}
    return {"status": "success", "response": text or "Agent returned an empty response"}


def lambda_handler(event, context):
    tool = _tool_name(context)
    if tool == "search_agents":
        query = (event.get("search_query") or "").strip()
        if not query:
            return {"status": "error", "message": "search_query is required"}
        return search_agents(query)
    if tool == "invoke_agent":
        arn, message = event.get("agent_runtime_arn"), (event.get("message") or "").strip()
        if not arn or not message:
            return {"status": "error", "message": "agent_runtime_arn and message are required"}
        return invoke_agent(arn, message, _identity(context), _trace_context(context))
    return {"status": "error", "message": f"unknown tool: {tool}"}
