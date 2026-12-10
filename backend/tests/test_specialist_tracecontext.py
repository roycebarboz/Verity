"""A specialist's spans join the Harness's trace.

AgentCore Runtime hands the container the caller's trace as an X-Ray header and drops
`traceparent`; ddtrace only reads `traceparent`, so the server rewrites one into the other
before ddtrace sees the request.
"""

import asyncio

from agents.specialist.tracecontext import traceparent_from_xray, with_traceparent

XRAY = "Root=1-6ae94626-1974c57c0e9073731ec32d15;Parent=53995c3f42cd8ad8;Sampled=1"


def test_an_xray_header_becomes_a_w3c_traceparent_with_the_same_trace_and_parent():
    assert traceparent_from_xray(XRAY) == "00-6ae946261974c57c0e9073731ec32d15-53995c3f42cd8ad8-01"


def test_an_unsampled_xray_header_is_still_recorded():
    """The Harness's own spans are exported regardless, so the specialist's half must be too."""
    assert traceparent_from_xray(XRAY.replace("Sampled=1", "Sampled=0")).endswith("-01")


def test_an_xray_header_without_a_parent_or_root_gives_no_traceparent():
    assert traceparent_from_xray("Root=1-6ae94626-1974c57c0e9073731ec32d15") is None
    assert traceparent_from_xray("Parent=53995c3f42cd8ad8;Sampled=1") is None
    assert traceparent_from_xray("garbage") is None


def received_headers(headers: list[tuple[bytes, bytes]]) -> dict[bytes, bytes]:
    seen = {}

    async def app(scope, receive, send):
        seen.update(scope["headers"])

    asyncio.run(with_traceparent(app)({"type": "http", "headers": headers}, None, None))
    return seen


def test_the_app_sees_a_traceparent_derived_from_the_xray_header():
    seen = received_headers([(b"x-amzn-trace-id", XRAY.encode())])

    assert seen[b"traceparent"] == b"00-6ae946261974c57c0e9073731ec32d15-53995c3f42cd8ad8-01"


HARNESS = "00-6ae946261974c57c0e9073731ec32d15-7441c4d1b3ab9f07-01"


def test_the_harness_span_in_baggage_wins_over_the_runtimes_xray_parent():
    """The Runtime swaps in a parent Datadog never sees; the baggage keeps the Harness's span."""
    seen = received_headers(
        [
            (b"x-amzn-trace-id", XRAY.encode()),
            (b"baggage", f"session.id=s-1,verity.parent={HARNESS}".encode()),
        ]
    )

    assert seen[b"traceparent"] == HARNESS.encode()


def test_the_harness_span_becomes_the_llm_observability_parent_and_its_session_is_shared():
    """In LLM Observability the specialist's agent span nests under the Harness's tool call."""
    seen = received_headers(
        [
            (b"x-amzn-trace-id", XRAY.encode()),
            (b"baggage", f"verity.parent={HARNESS},verity.session=74534f29-6c46".encode()),
        ]
    )

    parent = int("7441c4d1b3ab9f07", 16)
    assert (
        seen[b"tracestate"]
        == f"dd=s:1;t.llmobs_parent_id:{parent};t.llmobs_sid:74534f29-6c46".encode()
    )


def test_without_a_harness_span_there_is_no_llm_observability_parent():
    """The X-Ray parent is the Runtime's span, which LLM Observability never sees."""
    assert b"tracestate" not in received_headers([(b"x-amzn-trace-id", XRAY.encode())])


def test_a_session_that_would_break_tracestate_is_left_out():
    seen = received_headers([(b"baggage", f"verity.parent={HARNESS},verity.session=a;b".encode())])

    assert b"llmobs_sid" not in seen[b"tracestate"]


def test_a_malformed_baggage_parent_falls_back_to_the_xray_header():
    seen = received_headers(
        [(b"x-amzn-trace-id", XRAY.encode()), (b"baggage", b"verity.parent=not-a-traceparent")]
    )

    assert seen[b"traceparent"] == b"00-6ae946261974c57c0e9073731ec32d15-53995c3f42cd8ad8-01"


def test_a_traceparent_the_caller_already_sent_is_kept():
    mine = b"00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"

    seen = received_headers([(b"traceparent", mine), (b"x-amzn-trace-id", XRAY.encode())])

    assert seen[b"traceparent"] == mine


def test_a_request_without_trace_headers_passes_through_unchanged():
    assert received_headers([(b"content-type", b"application/json")]) == {
        b"content-type": b"application/json"
    }
