"""Layer 6 (so far): the Datadog key (Secrets Manager) and site (SSM) the agent sidecars use.

DD_API_KEY=... python -m provisioning.l6_datadog up|down
"""

import os
import sys

import boto3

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
from provisioning.l2_inference import delete_secret, put_secret, secret_exists

DD_SECRET = "verity/datadog_api_key"
DEFAULT_SITE = "us5.datadoghq.com"


def site_param() -> str:
    return param_name("l6", "dd_site")


def steps(ssm, secrets) -> list[Step]:
    def create_key() -> None:
        key = os.environ.get("DD_API_KEY")
        if key:
            put_secret(secrets, DD_SECRET, key)
        elif not secret_exists(secrets, DD_SECRET):
            sys.exit("set DD_API_KEY to store the Datadog key in Secrets Manager")

    def create_site() -> None:
        if get_param(ssm, site_param()) is None:
            put_param(ssm, site_param(), os.environ.get("DD_SITE", DEFAULT_SITE))

    return [
        Step("Datadog key", create_key, lambda: delete_secret(secrets, DD_SECRET)),
        Step("Datadog site", create_site, lambda: delete_param(ssm, site_param())),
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
        sys.exit("usage: python -m provisioning.l6_datadog up|down")
    {"up": up, "down": down}[action]()
