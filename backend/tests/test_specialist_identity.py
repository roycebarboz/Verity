"""Seam 1: a specialist's tool calls the Tool gateway as the signed-in Customer.

The identity assertion is read, in code, from the metadata of the A2A request the specialist is
serving; the model is never given it and never supplies it. Only the Gateway client is faked.
"""

from types import SimpleNamespace

import pytest
from agents.specialist.identity import call_as_customer


class FakeGateway:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def call_tool(self, name: str, arguments: dict) -> dict:
        self.calls.append((name, arguments))
        return {"ok": True}


def tool_context(metadata):
    """What Strands hands a tool: the A2A request context rides in the invocation state."""
    request = SimpleNamespace(message=SimpleNamespace(metadata=metadata))
    return SimpleNamespace(invocation_state={"a2a_request_context": request})


def test_the_gateway_is_called_with_the_identity_from_the_request_metadata():
    gateway = FakeGateway()

    result = call_as_customer(
        gateway,
        "refund-tools___check_eligible",
        tool_context({"identity": "aaa.bbb.ccc"}),
    )

    assert result == {"ok": True}
    assert gateway.calls == [("refund-tools___check_eligible", {"identity": "aaa.bbb.ccc"})]


def test_the_models_own_arguments_are_sent_alongside_the_identity():
    gateway = FakeGateway()

    call_as_customer(
        gateway,
        "refund-tools___process_refund",
        tool_context({"identity": "aaa.bbb.ccc"}),
        {"months": 4, "amount": "1796.40", "reason": "confirmed"},
    )

    assert gateway.calls[0][1] == {
        "identity": "aaa.bbb.ccc",
        "months": 4,
        "amount": "1796.40",
        "reason": "confirmed",
    }


def test_an_identity_the_model_supplies_cannot_override_the_requests():
    gateway = FakeGateway()

    call_as_customer(
        gateway,
        "refund-tools___process_refund",
        tool_context({"identity": "real.token.here"}),
        {"identity": "forged.token.here", "months": 4},
    )

    assert gateway.calls[0][1]["identity"] == "real.token.here"


@pytest.mark.parametrize(
    "context",
    [
        pytest.param(tool_context(None), id="no metadata"),
        pytest.param(tool_context({}), id="no identity"),
        pytest.param(tool_context({"identity": ""}), id="empty identity"),
        pytest.param(tool_context({"identity": 42}), id="not a string"),
        pytest.param(SimpleNamespace(invocation_state={}), id="no request context"),
    ],
)
def test_without_an_identity_nothing_is_sent_to_the_gateway(context):
    gateway = FakeGateway()

    result = call_as_customer(gateway, "refund-tools___check_eligible", context)

    assert set(result) == {"error"}
    assert gateway.calls == []
