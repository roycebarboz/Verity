"""Seam 1: the KB tool Lambda, driven with the event and context the Tool gateway sends.

Only the Bedrock Knowledge Base client is stubbed; no AWS credentials or network access.
"""

from types import SimpleNamespace

import boto3
import pytest
from botocore.stub import Stubber
from tools.kb import handler

KB_ID = "KB12345678"


def gateway_context(tool: str = "search_kb"):
    """The Gateway names the tool in the Lambda client context, as `<target>___<tool>`."""
    custom = {"bedrockAgentCoreToolName": f"kb-tools___{tool}"}
    return SimpleNamespace(client_context=SimpleNamespace(custom=custom))


def hit(text: str, uri: str, score: float = 0.5) -> dict:
    return {
        "content": {"type": "TEXT", "text": text},
        "location": {"type": "S3", "s3Location": {"uri": uri}},
        "score": score,
    }


@pytest.fixture
def bedrock(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KB_ID", KB_ID)
    client = boto3.client(
        "bedrock-agent-runtime",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    monkeypatch.setattr(handler, "_bedrock", lambda: client)
    with Stubber(client) as stubber:
        yield stubber


def test_search_kb_returns_content_with_source_document_names(bedrock):
    bedrock.add_response(
        "retrieve",
        {
            "retrievalResults": [
                hit("Rotate keys under Settings.", "s3://bkt/kb/faq_api_key_rotation.md", 0.91),
                hit("Keys expire after 90 days.", "s3://bkt/kb/policy_security_incident.md", 0.7),
            ]
        },
        expected_params={
            "knowledgeBaseId": KB_ID,
            "retrievalQuery": {"text": "how do I rotate an API key"},
            "retrievalConfiguration": {"vectorSearchConfiguration": {"numberOfResults": 5}},
        },
    )

    result = handler.lambda_handler({"query": "how do I rotate an API key"}, gateway_context())

    assert result == {
        "results": [
            {
                "text": "Rotate keys under Settings.",
                "source": "faq_api_key_rotation.md",
                "score": 0.91,
            },
            {
                "text": "Keys expire after 90 days.",
                "source": "policy_security_incident.md",
                "score": 0.7,
            },
        ]
    }


def test_search_kb_without_a_query_is_refused_without_calling_bedrock(bedrock):
    assert handler.lambda_handler({}, gateway_context()) == {"error": "query is required"}
    assert handler.lambda_handler({"query": "  "}, gateway_context()) == {
        "error": "query is required"
    }


def test_an_unknown_tool_is_refused_without_calling_bedrock(bedrock):
    result = handler.lambda_handler({"query": "x"}, gateway_context("drop_tables"))
    assert result == {"error": "unknown tool: drop_tables"}
