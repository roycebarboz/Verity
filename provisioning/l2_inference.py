"""Layer 2: the OpenAI key (Secrets Manager), each specialist's model name and the Harness's
Bedrock model ID (SSM).

    OPENAI_API_KEY=sk-... python -m provisioning.l2_inference up|down

Models are set in SSM so they can change without a code change; the key never leaves Secrets
Manager. Re-running keeps a model the operator already changed.
"""

import os
import sys

import boto3

from agents.specialist.config import OPENAI_SECRET, model_param
from provisioning.common import (
    Step,
    delete_param,
    get_param,
    param_name,
    put_param,
    region,
    run_create,
    run_teardown,
    ssm_client,
)

DEFAULT_MODELS = {
    "knowledge": "openai/gpt-4.1-mini",
    "account": "openai/gpt-4.1-mini",
    "refund": "openai/gpt-4.1-mini",
    "escalation": "openai/gpt-4.1-mini",
}
DEFAULT_HARNESS_MODEL = "us.anthropic.claude-sonnet-4-6"  # a Bedrock model ID, not LiteLLM


def harness_model_param() -> str:
    return param_name("l2", "harness_model_id")


def put_secret(secrets, name: str, value: str) -> None:
    try:
        secrets.create_secret(Name=name, SecretString=value)
    except secrets.exceptions.ResourceExistsException:
        secrets.put_secret_value(SecretId=name, SecretString=value)


def delete_secret(secrets, name: str) -> None:
    try:
        secrets.delete_secret(SecretId=name, ForceDeleteWithoutRecovery=True)
    except secrets.exceptions.ResourceNotFoundException:
        pass


def secret_exists(secrets, name: str) -> bool:
    try:
        secrets.describe_secret(SecretId=name)
        return True
    except secrets.exceptions.ResourceNotFoundException:
        return False


def steps(ssm, secrets) -> list[Step]:
    def create_key() -> None:
        key = os.environ.get("OPENAI_API_KEY")
        if key:
            put_secret(secrets, OPENAI_SECRET, key)
        elif not secret_exists(secrets, OPENAI_SECRET):
            sys.exit("set OPENAI_API_KEY to store the OpenAI key in Secrets Manager")

    def create_model(agent: str) -> None:
        if get_param(ssm, model_param(agent)) is None:  # never clobber an operator's choice
            put_param(ssm, model_param(agent), DEFAULT_MODELS[agent])

    def create_harness_model() -> None:
        if get_param(ssm, harness_model_param()) is None:  # never clobber an operator's choice
            put_param(ssm, harness_model_param(), DEFAULT_HARNESS_MODEL)

    return [
        Step("OpenAI key", create_key, lambda: delete_secret(secrets, OPENAI_SECRET)),
        *(
            Step(
                f"{agent} model",
                lambda agent=agent: create_model(agent),
                lambda agent=agent: delete_param(ssm, model_param(agent)),
            )
            for agent in DEFAULT_MODELS
        ),
        Step(
            "Harness model",
            create_harness_model,
            lambda: delete_param(ssm, harness_model_param()),
        ),
    ]


def up(ssm=None, secrets=None) -> None:
    run_create(
        steps(ssm or ssm_client(), secrets or boto3.client("secretsmanager", region_name=region()))
    )


def down(ssm=None, secrets=None) -> None:
    run_teardown(
        steps(ssm or ssm_client(), secrets or boto3.client("secretsmanager", region_name=region()))
    )


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l2_inference up|down")
    {"up": up, "down": down}[action]()
