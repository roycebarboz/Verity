"""Specialist start-up: everything a specialist agent needs is read from AWS when it boots.

SSM, Secrets Manager and Cognito run against moto; the AgentCore Config bundle API isn't in
moto, so a tiny fake stands in for it. No AWS credentials or network access.
"""

import boto3
import pytest
from moto import mock_aws

from agents.specialist.config import (
    OPENAI_SECRET,
    SpecialistConfigError,
    bundle_id_param,
    load_config,
    model_param,
)
from provisioning.common import DEFAULT_REGION, param_name, put_param

PROMPT = "You answer CloudOps questions from the knowledge base."


class FakeConfigBundles:
    """The one call a specialist makes to the Config bundle API."""

    def __init__(self, components: dict):
        self.components = components
        self.asked: list[str] = []

    def get_configuration_bundle(self, bundleId: str, **_):
        self.asked.append(bundleId)
        return {"bundleId": bundleId, "versionId": "v-7", "components": self.components}


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch):
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(key, "testing")
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    with mock_aws():
        yield {
            "ssm": boto3.client("ssm", region_name=DEFAULT_REGION),
            "secrets": boto3.client("secretsmanager", region_name=DEFAULT_REGION),
            "cognito": boto3.client("cognito-idp", region_name=DEFAULT_REGION),
        }


def provision(aws, *, prompt_component: dict | None = None) -> FakeConfigBundles:
    """Lay out what provisioning leaves behind for the Knowledge agent."""
    ssm = aws["ssm"]
    put_param(ssm, model_param("knowledge"), "openai/gpt-4.1-mini")
    put_param(ssm, bundle_id_param(), "bundle-1")
    put_param(ssm, param_name("l3", "gateway_url"), "https://gw.example/mcp")
    put_param(ssm, param_name("l3", "token_endpoint"), "https://auth.example/oauth2/token")
    put_param(ssm, param_name("l3", "gateway_scope"), "verity-gateway/invoke")
    aws["secrets"].create_secret(Name=OPENAI_SECRET, SecretString="sk-test")
    pool_id = aws["cognito"].create_user_pool(PoolName="p")["UserPool"]["Id"]
    client = aws["cognito"].create_user_pool_client(
        UserPoolId=pool_id, ClientName="m2m", GenerateSecret=True
    )["UserPoolClient"]
    put_param(ssm, param_name("l3", "user_pool_id"), pool_id)
    put_param(ssm, param_name("l3", "gateway_client_id"), client["ClientId"])
    component = prompt_component or {
        "configuration": {"systemPrompt": PROMPT, "promptVersion": "v1"}
    }
    return FakeConfigBundles({"knowledge": component})


def test_boot_reads_model_key_prompt_and_gateway_credentials(aws):
    bundles = provision(aws)

    config = load_config("knowledge", control=bundles, **aws)

    assert config.model == "openai/gpt-4.1-mini"
    assert config.openai_api_key == "sk-test"
    assert config.system_prompt == PROMPT
    assert config.prompt_version == "v1"
    assert bundles.asked == ["bundle-1"]
    assert config.gateway_url == "https://gw.example/mcp"
    assert config.token_endpoint == "https://auth.example/oauth2/token"
    assert config.scope == "verity-gateway/invoke"
    assert config.client_id
    assert config.client_secret  # fetched from Cognito, never stored anywhere else


def test_changing_the_model_in_ssm_changes_the_booted_model(aws):
    bundles = provision(aws)
    put_param(aws["ssm"], model_param("knowledge"), "openai/gpt-5-mini")

    assert load_config("knowledge", control=bundles, **aws).model == "openai/gpt-5-mini"


def test_boot_fails_clearly_when_the_bundle_has_no_prompt_for_the_agent(aws):
    bundles = provision(aws)
    bundles.components = {"refund": bundles.components["knowledge"]}

    with pytest.raises(SpecialistConfigError, match="knowledge"):
        load_config("knowledge", control=bundles, **aws)


def test_boot_fails_clearly_when_a_required_parameter_is_missing(aws):
    bundles = provision(aws)
    aws["ssm"].delete_parameter(Name=model_param("knowledge"))

    with pytest.raises(SpecialistConfigError, match=model_param("knowledge")):
        load_config("knowledge", control=bundles, **aws)
