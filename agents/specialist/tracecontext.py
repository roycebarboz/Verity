"""Joins a specialist's spans to the Harness's trace.

The Registry Lambda passes the Harness's trace context to InvokeAgentRuntime, but AgentCore
Runtime hands it to the container only as `X-Amzn-Trace-Id` (X-Ray format), which ddtrace does
not read, and with the Runtime's own span as the parent, which Datadog never sees. The Lambda
therefore also sends the Harness's traceparent in baggage as `verity.parent`, and its session
as `verity.session`.

This ASGI wrapper sits outside ddtrace's middleware and adds a W3C `traceparent`, from the
baggage when it is there and from the X-Ray header otherwise, so the request span continues the
Harness's trace (nested under its tool call when the baggage made it) instead of starting one.
When the Harness's span is known it also adds a `tracestate` naming that span as the LLM
Observability parent and sharing its session; ddtrace reads `t.<tag>` entries as `_dd.p.<tag>`.
"""

import re

_ROOT = re.compile(r"Root=1-([0-9a-f]{8})-([0-9a-f]{24})")
_PARENT = re.compile(r"Parent=([0-9a-f]{16})")
_TRACEPARENT = re.compile(r"00-[0-9a-f]{32}-([0-9a-f]{16})-[0-9a-f]{2}")
_SESSION = re.compile(r"[A-Za-z0-9._-]{1,128}")  # nothing that would break tracestate


def traceparent_from_xray(header: str) -> str | None:
    root, parent = _ROOT.search(header), _PARENT.search(header)
    if root is None or parent is None:
        return None
    # Always sampled: the Harness exports all its spans, so the specialist's half must match.
    return f"00-{root.group(1)}{root.group(2)}-{parent.group(1)}-01"


def _baggage(header: str) -> dict[str, str]:
    entries = (entry.strip().partition("=") for entry in header.split(","))
    return {key: value.strip() for key, _, value in entries if key}


def traceparent_from_baggage(header: str) -> str | None:
    value = _baggage(header).get("verity.parent", "")
    return value if _TRACEPARENT.fullmatch(value) else None


def tracestate_from_baggage(header: str) -> str | None:
    baggage = _baggage(header)
    parent = _TRACEPARENT.fullmatch(baggage.get("verity.parent", ""))
    if parent is None:
        return None
    state = f"dd=s:1;t.llmobs_parent_id:{int(parent.group(1), 16)}"
    session = baggage.get("verity.session", "")
    if _SESSION.fullmatch(session):
        state += f";t.llmobs_sid:{session}"
    return state


def with_traceparent(app):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            if b"traceparent" not in headers:
                baggage = headers.get(b"baggage", b"").decode("latin-1")
                xray = headers.get(b"x-amzn-trace-id", b"").decode("latin-1")
                traceparent = traceparent_from_baggage(baggage) or traceparent_from_xray(xray)
                added = []
                if traceparent:
                    added.append((b"traceparent", traceparent.encode()))
                tracestate = tracestate_from_baggage(baggage)
                if tracestate:
                    added.append((b"tracestate", tracestate.encode()))
                if added:
                    scope = {**scope, "headers": [*scope["headers"], *added]}
        await app(scope, receive, send)

    return wrapped
