"""Calls a Gateway tool as the signed-in Customer, without the model ever touching the identity.

The registry Lambda attaches the Customer's identity assertion to the A2A message as metadata.
Strands passes that request to tools in the invocation state, so the tool reads the assertion
here, in code, and adds it to the call. The model sees neither the assertion nor a parameter for
it, so it can't mis-copy or substitute one.
"""

from agents.specialist.gateway import GatewayClient


def _identity(tool_context) -> str | None:
    request = tool_context.invocation_state.get("a2a_request_context")
    metadata = getattr(getattr(request, "message", None), "metadata", None) or {}
    identity = metadata.get("identity")
    return identity if isinstance(identity, str) and identity else None


def call_as_customer(
    gateway: GatewayClient, tool: str, tool_context, arguments: dict | None = None
) -> dict:
    identity = _identity(tool_context)
    if identity is None:
        return {"error": "no signed-in Customer on this request"}
    return gateway.call_tool(tool, {**(arguments or {}), "identity": identity})
