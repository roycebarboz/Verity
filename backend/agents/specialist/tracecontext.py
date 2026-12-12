"""Joins a specialist's spans to the Harness's trace.

The Registry Lambda passes the Harness's trace context to InvokeAgentRuntime, but AgentCore
Runtime hands it to the container only as `X-Amzn-Trace-Id` (X-Ray format), which ddtrace does
not read, and with the Runtime's own span as the parent, which Datadog never sees. The Lambda
therefore also sends the Harness's traceparent in baggage as `verity.parent`.

This ASGI wrapper sits outside ddtrace's middleware and adds a W3C `traceparent`, from the
baggage when it is there and from the X-Ray header otherwise, so the request span continues the
Harness's trace (nested under its tool call when the baggage made it) instead of starting one.

That nests the specialist under the Harness in APM. LLM Observability is left alone: Datadog
parents the Harness's top OTel span under the specialist's agent span, so also naming the
Harness's tool span as that agent span's LLM Observability parent closes a loop.
"""

import re

_ROOT = re.compile(r"Root=1-([0-9a-f]{8})-([0-9a-f]{24})")
_PARENT = re.compile(r"Parent=([0-9a-f]{16})")
_TRACEPARENT = re.compile(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}")


def traceparent_from_xray(header: str) -> str | None:
    root, parent = _ROOT.search(header), _PARENT.search(header)
    if root is None or parent is None:
        return None
    # Always sampled: the Harness exports all its spans, so the specialist's half must match.
    return f"00-{root.group(1)}{root.group(2)}-{parent.group(1)}-01"


def traceparent_from_baggage(header: str) -> str | None:
    for entry in header.split(","):
        key, _, value = entry.strip().partition("=")
        if key == "verity.parent" and _TRACEPARENT.fullmatch(value.strip()):
            return value.strip()
    return None


def with_traceparent(app):
    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            if b"traceparent" not in headers:
                baggage = headers.get(b"baggage", b"").decode("latin-1")
                xray = headers.get(b"x-amzn-trace-id", b"").decode("latin-1")
                traceparent = traceparent_from_baggage(baggage) or traceparent_from_xray(xray)
                if traceparent:
                    scope = {
                        **scope,
                        "headers": [*scope["headers"], (b"traceparent", traceparent.encode())],
                    }
        await app(scope, receive, send)

    return wrapped
