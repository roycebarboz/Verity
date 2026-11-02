"""Layer 3: a data tool Lambda and its target on the Tool gateway.

The shared provisioning for every Lambda that verifies the identity assertion; each one has a
thin script that names it (see l3_account_tools, l3_refund_tools). The Lambda verifies the
assertion with the key in Secrets Manager and acts only for the Customer named in it.
"""

import io
import json
import sys
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import boto3

from provisioning.common import (
    Step,
    delete_param,
    get_param,
    ignore_client_error,
    param_name,
    put_param,
    region,
    ssm_client,
    wait_until,
)
from provisioning.customers import IDENTITY_KEY_SECRET
from provisioning.l3_tool_gateway import _trust

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


@dataclass(frozen=True)
class ToolsSpec:
    key: str  # "account": the package under tools/ and the prefix of its SSM parameters
    description: str  # the gateway target's description
    schema: list  # the tools the target exposes
    statements: Callable[
        [str, str], list
    ]  # (region, account) -> IAM statements, beyond secret/logs
    env: dict = field(default_factory=dict)
    kb: bool = False  # needs the Knowledge Base ID

    @property
    def lambda_name(self) -> str:
        return (
            f"verity-{self.key}-tools"  # the Gateway role may invoke `verity-*-tools`
        )

    @property
    def role(self) -> str:
        return f"verity-{self.key}-tools-lambda-role"

    @property
    def target(self) -> str:
        return f"{self.key}-tools"  # tools are exposed as `<key>-tools___<tool>`

    @property
    def handler(self) -> str:
        return f"tools.{self.key}.handler.lambda_handler"

    @property
    def files(self) -> tuple[str, ...]:
        return (
            "__init__.py",
            "identity.py",
            f"{self.key}/__init__.py",
            f"{self.key}/handler.py",
        )


def _p(name: str) -> str:
    return param_name("l3", name)


class ToolsLayer:
    def __init__(self, spec: ToolsSpec, ssm=None):
        self.spec = spec
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.iam = boto3.client("iam", region_name=self.region)
        self.lam = boto3.client("lambda", region_name=self.region)
        self.control = boto3.client(
            "bedrock-agentcore-control", region_name=self.region
        )
        self.account = boto3.client(
            "sts", region_name=self.region
        ).get_caller_identity()["Account"]

    def package(self) -> bytes:
        """The handler and the identity verifier it shares with the other data Lambdas."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for rel in self.spec.files:
                z.write(TOOLS_DIR / rel, f"tools/{rel}")
        return buf.getvalue()

    def create_lambda(self) -> None:
        spec = self.spec
        with ignore_client_error("EntityAlreadyExists"):
            self.iam.create_role(
                RoleName=spec.role,
                AssumeRolePolicyDocument=_trust("lambda.amazonaws.com"),
            )
        acct, reg = self.account, self.region
        env = {"IDENTITY_KEY_SECRET": IDENTITY_KEY_SECRET, **spec.env}
        statements = spec.statements(reg, acct)
        if spec.kb:
            kb_id = get_param(self.ssm, param_name("l1", "kb_id"))
            if kb_id is None:
                sys.exit("run provisioning.l1_knowledge_base first")
            env["KB_ID"] = kb_id
            statements.append(
                {
                    "Effect": "Allow",
                    "Action": "bedrock:Retrieve",
                    "Resource": f"arn:aws:bedrock:{reg}:{acct}:knowledge-base/{kb_id}",
                }
            )
        self.iam.put_role_policy(
            RoleName=spec.role,
            PolicyName=spec.lambda_name,
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        *statements,
                        {
                            "Effect": "Allow",
                            "Action": "secretsmanager:GetSecretValue",
                            "Resource": (
                                f"arn:aws:secretsmanager:{reg}:{acct}:secret:{IDENTITY_KEY_SECRET}-*"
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
        code = self.package()
        settings = {
            "Runtime": "python3.12",
            "Role": f"arn:aws:iam::{acct}:role/{spec.role}",
            "Handler": spec.handler,
            "Timeout": 30,
            "Environment": {"Variables": env},
        }
        name = spec.lambda_name
        for attempt in range(6):
            try:
                try:
                    arn = self.lam.create_function(
                        FunctionName=name, Code={"ZipFile": code}, **settings
                    )["FunctionArn"]
                except self.lam.exceptions.ResourceConflictException:
                    self.lam.update_function_code(FunctionName=name, ZipFile=code)
                    self.lam.get_waiter("function_updated_v2").wait(FunctionName=name)
                    arn = self.lam.update_function_configuration(
                        FunctionName=name, **settings
                    )["FunctionArn"]
                break
            except self.lam.exceptions.InvalidParameterValueException:
                if attempt == 5:  # the new role is not assumable yet
                    raise
                time.sleep(10)
        self.lam.get_waiter("function_active_v2").wait(FunctionName=name)
        put_param(self.ssm, _p(f"{spec.key}_lambda_arn"), arn)

    def delete_lambda(self) -> None:
        spec = self.spec
        with ignore_client_error("ResourceNotFoundException"):
            self.lam.delete_function(FunctionName=spec.lambda_name)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(RoleName=spec.role, PolicyName=spec.lambda_name)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=spec.role)
        delete_param(self.ssm, _p(f"{spec.key}_lambda_arn"))

    def _gateway_id(self) -> str:
        gateway_id = get_param(self.ssm, _p("gateway_id"))
        if gateway_id is None:
            sys.exit("run provisioning.l3_tool_gateway first")
        return gateway_id

    def create_target(self) -> None:
        spec = self.spec
        gateway_id = self._gateway_id()
        config = {
            "mcp": {
                "lambda": {
                    "lambdaArn": get_param(self.ssm, _p(f"{spec.key}_lambda_arn")),
                    "toolSchema": {"inlinePayload": spec.schema},
                }
            }
        }
        creds = [{"credentialProviderType": "GATEWAY_IAM_ROLE"}]
        existing = {
            t["name"]: t["targetId"]
            for t in self.control.list_gateway_targets(
                gatewayIdentifier=gateway_id
            ).get("items", [])
        }
        if spec.target in existing:
            target_id = existing[spec.target]
            self.control.update_gateway_target(
                gatewayIdentifier=gateway_id,
                targetId=target_id,
                name=spec.target,
                targetConfiguration=config,
                credentialProviderConfigurations=creds,
            )
        else:
            target_id = self.control.create_gateway_target(
                gatewayIdentifier=gateway_id,
                name=spec.target,
                description=spec.description,
                targetConfiguration=config,
                credentialProviderConfigurations=creds,
            )["targetId"]

        def ready() -> bool:
            status = self.control.get_gateway_target(
                gatewayIdentifier=gateway_id, targetId=target_id
            )["status"]
            if status in ("FAILED", "UPDATE_UNSUCCESSFUL"):
                raise RuntimeError(f"gateway target entered {status}")
            return status == "READY"

        wait_until(ready, "the gateway target", interval=5)

    def delete_target(self) -> None:
        gateway_id = get_param(self.ssm, _p("gateway_id"))
        if gateway_id is None:
            return

        def listed() -> list[dict]:
            return self.control.list_gateway_targets(gatewayIdentifier=gateway_id).get(
                "items", []
            )

        with ignore_client_error("ResourceNotFoundException"):
            for t in listed():
                if t["name"] == self.spec.target:
                    self.control.delete_gateway_target(
                        gatewayIdentifier=gateway_id, targetId=t["targetId"]
                    )
                    wait_until(
                        lambda: (
                            not any(x["name"] == self.spec.target for x in listed())
                        ),
                        "the gateway target to delete",
                        interval=5,
                    )

    def steps(self) -> list[Step]:
        label = self.spec.key.capitalize()
        return [
            Step(f"{label} tool Lambda", self.create_lambda, self.delete_lambda),
            Step(f"{label} target", self.create_target, self.delete_target),
        ]
