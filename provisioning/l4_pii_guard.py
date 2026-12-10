"""Layer 4: the PII Guardrail and the response interceptor that applies it on the Tool gateway.

    python -m provisioning.l4_pii_guard up|down

Needs l3_tool_gateway. The Guardrail masks email, phone, address, card and bank account
numbers and similar; its ID goes to SSM.
The interceptor Lambda runs every tool result through it before the gateway responds.
"""

import io
import json
import sys
import time
import zipfile

import boto3
from botocore.exceptions import ClientError

from provisioning.common import (
    Step,
    delete_param,
    get_param,
    ignore_client_error,
    param_name,
    put_param,
    region,
    run_create,
    run_teardown,
    ssm_client,
    wait_until,
)
from provisioning.l3_tool_gateway import TOOLS_DIR, _trust

GUARDRAIL_NAME = "verity-pii"
GUARDRAIL_VERSION = "DRAFT"
PII_TYPES = (
    "EMAIL",
    "PHONE",
    "ADDRESS",
    "CREDIT_DEBIT_CARD_NUMBER",
    "CREDIT_DEBIT_CARD_CVV",
    "CREDIT_DEBIT_CARD_EXPIRY",
    "US_BANK_ACCOUNT_NUMBER",
    "US_BANK_ROUTING_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER",
)
INTERCEPTOR_LAMBDA = "verity-pii-interceptor"  # the Gateway role may invoke `verity-*-interceptor`
INTERCEPTOR_ROLE = "verity-pii-interceptor-lambda-role"


def _p(name: str) -> str:
    return param_name("l4", name)


class PiiGuardLayer:
    def __init__(self, ssm=None):
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.bedrock = boto3.client("bedrock", region_name=self.region)
        self.iam = boto3.client("iam", region_name=self.region)
        self.lam = boto3.client("lambda", region_name=self.region)
        self.control = boto3.client("bedrock-agentcore-control", region_name=self.region)
        self.account = boto3.client("sts", region_name=self.region).get_caller_identity()["Account"]

    # ---- Guardrail --------------------------------------------------------------------------

    def _guardrail_id(self) -> str | None:
        for page in self.bedrock.get_paginator("list_guardrails").paginate():
            for g in page["guardrails"]:
                if g["name"] == GUARDRAIL_NAME:
                    return g["id"]
        return None

    def create_guardrail(self) -> None:
        settings = {
            "name": GUARDRAIL_NAME,
            "description": "Masks personal details in Verity tool results",
            "sensitiveInformationPolicyConfig": {
                "piiEntitiesConfig": [
                    {
                        "type": t,
                        "action": "ANONYMIZE",
                        "inputAction": "NONE",  # only tool output is screened
                        "inputEnabled": False,
                        "outputAction": "ANONYMIZE",
                        "outputEnabled": True,
                    }
                    for t in PII_TYPES
                ]
            },
            "blockedInputMessaging": "Blocked.",
            "blockedOutputsMessaging": "Blocked.",
        }
        guardrail_id = self._guardrail_id()
        if guardrail_id is None:
            guardrail_id = self.bedrock.create_guardrail(**settings)["guardrailId"]
        else:
            self.bedrock.update_guardrail(guardrailIdentifier=guardrail_id, **settings)
        self.guardrail_id = guardrail_id
        put_param(self.ssm, _p("guardrail_id"), guardrail_id)

    def delete_guardrail(self) -> None:
        guardrail_id = self._guardrail_id()
        if guardrail_id:
            self.bedrock.delete_guardrail(guardrailIdentifier=guardrail_id)
        delete_param(self.ssm, _p("guardrail_id"))

    # ---- Interceptor Lambda -----------------------------------------------------------------

    def create_lambda(self) -> None:
        try:
            self.iam.create_role(
                RoleName=INTERCEPTOR_ROLE, AssumeRolePolicyDocument=_trust("lambda.amazonaws.com")
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "EntityAlreadyExists":
                raise
        self.iam.put_role_policy(
            RoleName=INTERCEPTOR_ROLE,
            PolicyName="verity-pii-interceptor",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": "bedrock:ApplyGuardrail",
                            "Resource": (
                                f"arn:aws:bedrock:{self.region}:{self.account}"
                                f":guardrail/{self.guardrail_id}"
                            ),
                        },
                        {
                            "Effect": "Allow",
                            "Action": [
                                "logs:CreateLogGroup",
                                "logs:CreateLogStream",
                                "logs:PutLogEvents",
                            ],
                            "Resource": "*",
                        },
                    ],
                }
            ),
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(TOOLS_DIR / "pii_interceptor" / "handler.py", "handler.py")
        settings = {
            "Runtime": "python3.12",
            "Role": f"arn:aws:iam::{self.account}:role/{INTERCEPTOR_ROLE}",
            "Handler": "handler.lambda_handler",
            "Timeout": 30,
            "Environment": {
                "Variables": {
                    "GUARDRAIL_ID": self.guardrail_id,
                    "GUARDRAIL_VERSION": GUARDRAIL_VERSION,
                }
            },
        }
        for attempt in range(6):
            try:
                try:
                    arn = self.lam.create_function(
                        FunctionName=INTERCEPTOR_LAMBDA,
                        Code={"ZipFile": buf.getvalue()},
                        **settings,
                    )["FunctionArn"]
                except self.lam.exceptions.ResourceConflictException:
                    self.lam.update_function_code(
                        FunctionName=INTERCEPTOR_LAMBDA, ZipFile=buf.getvalue()
                    )
                    self.lam.get_waiter("function_updated_v2").wait(FunctionName=INTERCEPTOR_LAMBDA)
                    arn = self.lam.update_function_configuration(
                        FunctionName=INTERCEPTOR_LAMBDA, **settings
                    )["FunctionArn"]
                break
            except self.lam.exceptions.InvalidParameterValueException:
                if attempt == 5:  # the new role is not assumable yet
                    raise
                time.sleep(10)
        self.lam.get_waiter("function_active_v2").wait(FunctionName=INTERCEPTOR_LAMBDA)
        self.lambda_arn = arn
        put_param(self.ssm, _p("interceptor_lambda_arn"), arn)

    def delete_lambda(self) -> None:
        with ignore_client_error("ResourceNotFoundException"):
            self.lam.delete_function(FunctionName=INTERCEPTOR_LAMBDA)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(
                RoleName=INTERCEPTOR_ROLE, PolicyName="verity-pii-interceptor"
            )
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=INTERCEPTOR_ROLE)
        delete_param(self.ssm, _p("interceptor_lambda_arn"))

    # ---- Gateway ----------------------------------------------------------------------------

    def _gateway_id(self) -> str:
        gateway_id = get_param(self.ssm, param_name("l3", "gateway_id"))
        if gateway_id is None:
            raise RuntimeError("no Tool gateway in SSM: run provisioning.l3_tool_gateway up")
        return gateway_id

    def _set_interceptors(self, interceptors: list[dict]) -> None:
        gateway_id = self._gateway_id()
        gw = self.control.get_gateway(gatewayIdentifier=gateway_id)
        self.control.update_gateway(
            gatewayIdentifier=gateway_id,
            name=gw["name"],
            roleArn=gw["roleArn"],
            protocolType=gw["protocolType"],
            authorizerType=gw["authorizerType"],
            authorizerConfiguration=gw["authorizerConfiguration"],
            interceptorConfigurations=interceptors,
        )

        def ready() -> bool:
            status = self.control.get_gateway(gatewayIdentifier=gateway_id)["status"]
            if status in ("FAILED", "UPDATE_UNSUCCESSFUL", "DELETING"):
                raise RuntimeError(f"gateway entered {status}")
            return status == "READY"

        wait_until(ready, "the gateway", interval=5)

    def attach_interceptor(self) -> None:
        self._set_interceptors(
            [
                {
                    "interceptor": {"lambda": {"arn": self.lambda_arn}},
                    "interceptionPoints": ["RESPONSE"],
                }
            ]
        )

    def detach_interceptor(self) -> None:
        if get_param(self.ssm, param_name("l3", "gateway_id")) is None:
            return  # the gateway is already gone
        with ignore_client_error("ResourceNotFoundException"):
            self._set_interceptors([])

    def steps(self) -> list[Step]:
        return [
            Step("PII Guardrail", self.create_guardrail, self.delete_guardrail),
            Step("PII interceptor Lambda", self.create_lambda, self.delete_lambda),
            Step("PII interceptor", self.attach_interceptor, self.detach_interceptor),
        ]


def up(ssm=None) -> None:
    run_create(PiiGuardLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(PiiGuardLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l4_pii_guard up|down")
    {"up": up, "down": down}[action]()
