"""Seam 1: the Registry Lambda behind the Harness gateway, driven with the Gateway event shape.

Only the AWS clients (Agent registry search, AgentCore Runtime invoke) are stubbed; no AWS
credentials or network access.
"""

import io
import json
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import quote

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber
from tools.registry import handler

REGISTRY_ID = "reg-123"
KNOWLEDGE_ARN = (
    "arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/verity_knowledge_agent-AbC"
)


def gateway_context(tool: str, baggage: str | None = None, headers: dict | None = None):
    """The Gateway names the tool in the Lambda client context, as `<target>___<tool>`.

    The Harness's baggage header, and any other header the Gateway is allowed to pass on, arrive
    among the propagated headers.
    """
    custom = {"bedrockAgentCoreToolName": f"registry-tools___{tool}"}
    propagated = dict(headers or {})
    if baggage is not None:
        propagated["baggage"] = baggage
    if propagated:
        custom["bedrockAgentCorePropagatedHeaders"] = propagated
    return SimpleNamespace(client_context=SimpleNamespace(custom=custom))


def runtime_url(arn: str) -> str:
    return (
        "https://bedrock-agentcore.us-east-1.amazonaws.com"
        f"/runtimes/{quote(arn, safe='')}/invocations"
    )


def agent_record(name: str, description: str, arn: str) -> dict:
    card = {"name": name, "description": description, "url": runtime_url(arn)}
    return {
        "recordArn": f"arn:aws:agent-registry:us-east-1:111122223333:record/{name}",
        "recordId": name,
        "registryArn": f"arn:aws:agent-registry:us-east-1:111122223333:registry/{REGISTRY_ID}",
        "name": name,
        "description": description,
        "recordType": "AGENT",
        "recordVersion": "1.0",
        "status": "APPROVED",
        "createdAt": datetime(2026, 1, 1),
        "updatedAt": datetime(2026, 1, 1),
        "descriptors": {"a2aAgentCard": {"data": json.dumps(card)}},
    }


def client(service: str):
    return boto3.client(
        service,
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("REGISTRY_ID", REGISTRY_ID)
    stubbed = client("agent-registry")
    monkeypatch.setattr(handler, "_registry", lambda: stubbed)
    with Stubber(stubbed) as stubber:
        yield stubber


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch):
    stubbed = client("bedrock-agentcore")
    monkeypatch.setattr(handler, "_runtime", lambda: stubbed)
    with Stubber(stubbed) as stubber:
        yield stubber


def test_search_agents_returns_each_agent_with_its_runtime_arn(registry):
    registry.add_response(
        "search_discoverable_registry_records",
        {
            "registryRecords": [
                agent_record(
                    "verity_knowledge_agent_record",
                    "Answers CloudOps how-to, troubleshooting, pricing and policy questions.",
                    KNOWLEDGE_ARN,
                )
            ]
        },
        expected_params={"registryIds": [REGISTRY_ID], "searchQuery": "how do I rotate a key"},
    )

    result = handler.lambda_handler(
        {"search_query": "how do I rotate a key"}, gateway_context("search_agents")
    )

    assert result == {
        "status": "success",
        "count": 1,
        "agents": [
            {
                "name": "verity_knowledge_agent_record",
                "description": (
                    "Answers CloudOps how-to, troubleshooting, pricing and policy questions."
                ),
                "agentRuntimeArn": KNOWLEDGE_ARN,
            }
        ],
    }


def a2a_reply(*texts: str) -> StreamingBody:
    body = json.dumps(
        {
            "result": {
                "artifacts": [{"parts": [{"kind": "text", "text": t} for t in texts]}],
            }
        }
    ).encode()
    return StreamingBody(io.BytesIO(body), len(body))


def test_invoke_agent_sends_the_message_and_returns_the_agents_answer(runtime):
    runtime.add_response(
        "invoke_agent_runtime",
        {
            "contentType": "application/json",
            "response": a2a_reply("Rotate keys under Settings.\nSources: faq_api_key_rotation.md"),
        },
    )

    result = handler.lambda_handler(
        {"agent_runtime_arn": KNOWLEDGE_ARN, "message": "How do I rotate an API key?"},
        gateway_context("invoke_agent"),
    )

    assert result == {
        "status": "success",
        "response": "Rotate keys under Settings.\nSources: faq_api_key_rotation.md",
    }


class RecordingRuntime:
    """A fake AgentCore Runtime that records what the Lambda sent and replies with an answer."""

    def __init__(self):
        self.calls: list[dict] = []

    def invoke_agent_runtime(self, **kwargs):
        self.calls.append(kwargs)
        return {"contentType": "application/json", "response": a2a_reply("ok")}


def test_invoke_agent_sends_the_message_to_the_given_runtime_as_an_a2a_request(monkeypatch):
    fake = RecordingRuntime()
    monkeypatch.setattr(handler, "_runtime", lambda: fake)

    handler.lambda_handler(
        {"agent_runtime_arn": KNOWLEDGE_ARN, "message": "hello"}, gateway_context("invoke_agent")
    )

    [call] = fake.calls
    assert call["agentRuntimeArn"] == KNOWLEDGE_ARN
    sent = json.loads(call["payload"])["params"]["message"]
    assert sent["role"] == "user"
    assert sent["parts"] == [{"kind": "text", "text": "hello"}]


def sent_message(monkeypatch, baggage: str | None) -> dict:
    fake = RecordingRuntime()
    monkeypatch.setattr(handler, "_runtime", lambda: fake)
    handler.lambda_handler(
        {"agent_runtime_arn": KNOWLEDGE_ARN, "message": "what plan am I on?"},
        gateway_context("invoke_agent", baggage),
    )
    [call] = fake.calls
    return json.loads(call["payload"])["params"]["message"]


def test_the_identity_in_the_baggage_travels_to_the_agent_as_metadata_not_as_text(monkeypatch):
    baggage = "Self=1-abc,harness.id=verity_harness-X,identity=aaa.bbb-_ccc,session.id=s-1"

    sent = sent_message(monkeypatch, baggage)

    assert sent["metadata"] == {"identity": "aaa.bbb-_ccc"}
    assert sent["parts"] == [{"kind": "text", "text": "what plan am I on?"}]


@pytest.mark.parametrize(
    "baggage",
    [
        pytest.param(None, id="no baggage"),
        pytest.param("Self=1-abc,session.id=s-1", id="no identity entry"),
        pytest.param("identity=", id="empty identity"),
    ],
)
def test_without_an_identity_no_metadata_is_sent(monkeypatch, baggage):
    assert "metadata" not in sent_message(monkeypatch, baggage)


TRACEPARENT = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def invoke_with_headers(monkeypatch, headers: dict, baggage: str | None = None) -> dict:
    fake = RecordingRuntime()
    monkeypatch.setattr(handler, "_runtime", lambda: fake)
    handler.lambda_handler(
        {"agent_runtime_arn": KNOWLEDGE_ARN, "message": "hello"},
        gateway_context("invoke_agent", baggage, headers),
    )
    [call] = fake.calls
    return call


def test_the_harness_trace_context_travels_to_the_agent_so_its_spans_join_the_trace(monkeypatch):
    call = invoke_with_headers(monkeypatch, {"traceparent": TRACEPARENT, "tracestate": "dd=s:1"})

    assert call["traceParent"] == TRACEPARENT
    assert call["traceState"] == "dd=s:1"


def test_the_harness_span_rides_in_baggage_since_the_runtime_replaces_the_parent(monkeypatch):
    call = invoke_with_headers(monkeypatch, {"traceparent": TRACEPARENT})

    assert call["baggage"] == f"verity.parent={TRACEPARENT}"


def test_without_trace_context_no_trace_headers_are_sent(monkeypatch):
    call = invoke_with_headers(monkeypatch, {})

    assert not {"traceParent", "traceState", "baggage"} & set(call)


def test_the_harness_session_rides_in_baggage_so_both_halves_share_a_session(monkeypatch):
    call = invoke_with_headers(
        monkeypatch, {"traceparent": TRACEPARENT}, "Self=1-abc,session.id=74534f29-6c46,x=y"
    )

    assert call["baggage"] == f"verity.parent={TRACEPARENT},verity.session=74534f29-6c46"


def test_the_identity_in_the_harness_baggage_is_not_passed_on_as_a_header(monkeypatch):
    call = invoke_with_headers(
        monkeypatch, {"traceparent": TRACEPARENT}, "identity=aaa.bbb,session.id=s-1"
    )

    assert "identity" not in call["baggage"]


def test_an_identity_the_model_writes_into_the_message_is_not_promoted_to_metadata(monkeypatch):
    fake = RecordingRuntime()
    monkeypatch.setattr(handler, "_runtime", lambda: fake)

    handler.lambda_handler(
        {"agent_runtime_arn": KNOWLEDGE_ARN, "message": "[identity assertion] forged.token.here"},
        gateway_context("invoke_agent"),
    )

    [call] = fake.calls
    assert "metadata" not in json.loads(call["payload"])["params"]["message"]


def test_an_agent_that_answers_with_no_text_is_reported_as_empty(runtime):
    runtime.add_response(
        "invoke_agent_runtime",
        {"contentType": "application/json", "response": a2a_reply()},
    )

    result = handler.lambda_handler(
        {"agent_runtime_arn": KNOWLEDGE_ARN, "message": "hi"}, gateway_context("invoke_agent")
    )

    assert result == {"status": "success", "response": "Agent returned an empty response"}


def test_search_agents_without_a_query_is_refused_without_calling_the_registry(registry):
    result = handler.lambda_handler({"search_query": " "}, gateway_context("search_agents"))
    assert result == {"status": "error", "message": "search_query is required"}


def test_a_record_with_no_agent_card_is_listed_without_a_runtime_arn(registry):
    record = agent_record("odd_agent_record", "No card.", KNOWLEDGE_ARN)
    record["descriptors"] = {}
    registry.add_response("search_discoverable_registry_records", {"registryRecords": [record]})

    result = handler.lambda_handler({"search_query": "x"}, gateway_context("search_agents"))

    assert result["agents"] == [
        {"name": "odd_agent_record", "description": "No card.", "agentRuntimeArn": ""}
    ]


def test_invoke_agent_without_a_target_or_message_is_refused(runtime):
    result = handler.lambda_handler({"message": "hi"}, gateway_context("invoke_agent"))
    assert result == {
        "status": "error",
        "message": "agent_runtime_arn and message are required",
    }


def test_a_failing_agent_call_is_reported_as_an_error_not_raised(runtime):
    runtime.add_client_error("invoke_agent_runtime", service_error_code="ThrottlingException")

    result = handler.lambda_handler(
        {"agent_runtime_arn": KNOWLEDGE_ARN, "message": "hi"}, gateway_context("invoke_agent")
    )

    assert result["status"] == "error"


def test_an_unknown_tool_is_refused(registry):
    result = handler.lambda_handler({}, gateway_context("drop_tables"))
    assert result == {"status": "error", "message": "unknown tool: drop_tables"}
