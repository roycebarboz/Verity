"""What a specialist agent reads from AWS when it boots.

The model name comes from SSM, the OpenAI key from Secrets Manager, the prompt (and its version)
from the AgentCore Config bundle, and the machine-client credentials for the Tool gateway from
Cognito. Provisioning writes these same names, so it imports them from here.
"""

from dataclasses import dataclass

from botocore.exceptions import ClientError

SSM_PREFIX = "/verity"
OPENAI_SECRET = "verity/openai_api_key"
BUNDLE_BRANCH = "mainline"


class SpecialistConfigError(RuntimeError):
    pass


def _l3(name: str) -> str:
    return f"{SSM_PREFIX}/l3/{name}"


def model_param(agent: str) -> str:
    return f"{SSM_PREFIX}/agents/{agent}/model"


def bundle_id_param() -> str:
    return f"{SSM_PREFIX}/l7/config_bundle_id"


@dataclass(frozen=True)
class SpecialistConfig:
    model: str
    openai_api_key: str
    system_prompt: str
    prompt_version: str
    gateway_url: str
    token_endpoint: str
    scope: str
    client_id: str
    client_secret: str


def _param(ssm, name: str) -> str:
    try:
        return ssm.get_parameter(Name=name)["Parameter"]["Value"]
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            raise SpecialistConfigError(f"missing SSM parameter {name}") from e
        raise


def load_config(agent: str, *, ssm, secrets, cognito, control) -> SpecialistConfig:
    model = _param(ssm, model_param(agent))
    bundle = control.get_configuration_bundle(
        bundleId=_param(ssm, bundle_id_param()), branchName=BUNDLE_BRANCH
    )
    component = bundle["components"].get(agent)
    if component is None:
        raise SpecialistConfigError(f"the Config bundle has no prompt for {agent!r}")
    prompt = component["configuration"]

    client_id = _param(ssm, _l3("gateway_client_id"))
    client = cognito.describe_user_pool_client(
        UserPoolId=_param(ssm, _l3("user_pool_id")), ClientId=client_id
    )["UserPoolClient"]

    return SpecialistConfig(
        model=model,
        openai_api_key=secrets.get_secret_value(SecretId=OPENAI_SECRET)["SecretString"],
        system_prompt=prompt["systemPrompt"],
        prompt_version=prompt["promptVersion"],
        gateway_url=_param(ssm, _l3("gateway_url")),
        token_endpoint=_param(ssm, _l3("token_endpoint")),
        scope=_param(ssm, _l3("gateway_scope")),
        client_id=client_id,
        client_secret=client["ClientSecret"],
    )
