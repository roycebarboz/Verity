"""Seam 2: the response interceptor on the Tool gateway, driven with the Gateway event shape.

Bedrock's ApplyGuardrail is stubbed at the client boundary with a stand-in that masks the way the
real PII policy does: it replaces what it finds with `{EMAIL}` and so on.
"""

import json
import re

import pytest
from botocore.exceptions import ClientError
from tools.pii_interceptor import handler

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"\+?\d[\d ()-]{8,}\d")


class StubGuardrail:
    def __init__(self, fail: bool = False):
        self.calls: list[dict] = []
        self.fail = fail

    def apply_guardrail(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise ClientError({"Error": {"Code": "ThrottlingException"}}, "ApplyGuardrail")
        text = kwargs["content"][0]["text"]["text"]
        masked = PHONE.sub("{PHONE}", EMAIL.sub("{EMAIL}", text))
        if masked == text:
            return {"action": "NONE", "outputs": []}
        return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": masked}]}


@pytest.fixture
def guardrail(monkeypatch: pytest.MonkeyPatch) -> StubGuardrail:
    stub = StubGuardrail()
    monkeypatch.setenv("GUARDRAIL_ID", "gr-123")
    monkeypatch.setenv("GUARDRAIL_VERSION", "DRAFT")
    monkeypatch.setattr(handler, "_client", lambda: stub)
    return stub


def gateway_event(result: dict, method: str = "tools/call", status: int = 200) -> dict:
    request = {"jsonrpc": "2.0", "id": 1, "method": method}
    return {
        "interceptorInputVersion": "1.0",
        "mcp": {
            "gatewayRequest": {"path": "/mcp", "httpMethod": "POST", "body": request},
            "gatewayResponse": {
                "statusCode": status,
                "headers": {"Mcp-Session-Id": "s1"},
                "body": {"jsonrpc": "2.0", "id": 1, "result": result},
            },
        },
    }


def tool_result(payload: dict) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}


def transformed(output: dict) -> dict:
    assert output["interceptorOutputVersion"] == "1.0"
    return output["mcp"]["transformedGatewayResponse"]


def test_contact_details_in_a_tool_result_are_masked(guardrail):
    account = {
        "customer_id": "cust-pro-8m",
        "plan": "Professional",
        "email": "pro8@cloudops.example",
    }
    response = transformed(handler.lambda_handler(gateway_event(tool_result(account)), None))

    text = response["body"]["result"]["content"][0]["text"]
    assert json.loads(text) == {**account, "email": "{EMAIL}"}
    assert "cloudops.example" not in text


def test_everything_else_in_the_response_passes_through_unchanged(guardrail):
    account = {
        "customer_id": "cust-starter",
        "plan": "Starter",
        "price": "99.00",
        "phone": "+1 415 555 0134",
    }
    result = tool_result(account)
    response = transformed(handler.lambda_handler(gateway_event(result), None))

    assert response["statusCode"] == 200
    assert response["headers"] == {"Mcp-Session-Id": "s1"}
    assert response["body"]["jsonrpc"] == "2.0"
    assert response["body"]["id"] == 1
    assert response["body"]["result"]["isError"] is False
    assert json.loads(response["body"]["result"]["content"][0]["text"]) == {
        **account,
        "phone": "{PHONE}",
    }


def test_a_result_with_no_personal_details_is_returned_as_it_came(guardrail):
    result = tool_result(
        {"plan": "Starter", "invoices": [{"invoice_id": "INV-1", "amount": "99.00"}]}
    )
    response = transformed(handler.lambda_handler(gateway_event(result), None))
    assert response["body"]["result"] == result


def test_the_text_is_screened_as_output_by_the_configured_guardrail(guardrail):
    handler.lambda_handler(gateway_event(tool_result({"email": "a@b.example"})), None)

    (call,) = guardrail.calls
    assert call["guardrailIdentifier"] == "gr-123"
    assert call["guardrailVersion"] == "DRAFT"
    assert call["source"] == "OUTPUT"


def test_every_text_part_is_masked_and_other_parts_are_left_alone(guardrail):
    image = {"type": "image", "data": "AAAA", "mimeType": "image/png"}
    result = {
        "content": [
            {"type": "text", "text": "mail a@b.example"},
            image,
            {"type": "text", "text": "no details here"},
        ]
    }
    response = transformed(handler.lambda_handler(gateway_event(result), None))

    assert response["body"]["result"]["content"] == [
        {"type": "text", "text": "mail {EMAIL}"},
        image,
        {"type": "text", "text": "no details here"},
    ]


def test_responses_that_are_not_tool_calls_are_not_screened(guardrail):
    tools = {"tools": [{"name": "search_kb", "description": "Mail help@cloudops.example"}]}
    response = transformed(handler.lambda_handler(gateway_event(tools, method="tools/list"), None))

    assert response["body"]["result"] == tools
    assert guardrail.calls == []


def test_an_error_response_is_not_screened(guardrail):
    event = gateway_event({}, status=403)
    event["mcp"]["gatewayResponse"]["body"] = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000}}
    response = transformed(handler.lambda_handler(event, None))

    assert response["statusCode"] == 403
    assert response["body"]["error"] == {"code": -32000}
    assert guardrail.calls == []


def test_when_the_guardrail_cannot_be_reached_nothing_unmasked_is_returned(guardrail):
    guardrail.fail = True
    secret = "a@b.example"
    response = transformed(
        handler.lambda_handler(gateway_event(tool_result({"email": secret})), None)
    )

    assert secret not in json.dumps(response)
    assert response["body"]["result"]["isError"] is True
