"""Layer 3: the Account tool Lambda and its target on the Tool gateway.

    python -m provisioning.l3_account_tools up|down

Needs l1_accounts and l3_tool_gateway. The Lambda verifies the identity assertion with the key
in Secrets Manager and reads only the Customer named in it.
"""

import io
import json
import sys
import time
import zipfile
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
    run_create,
    run_teardown,
    ssm_client,
    wait_until,
)
from provisioning.customers import ACCOUNTS_TABLE, IDENTITY_KEY_SECRET, INVOICES_TABLE
from provisioning.l3_tool_gateway import _trust

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
LAMBDA = "verity-account-tools"  # the Gateway role may invoke `verity-*-tools`
LAMBDA_ROLE = "verity-account-tools-lambda-role"
TARGET = "account-tools"  # tools are exposed as `account-tools___<tool>`
SCHEMA = [
    {
        "name": "check_account_details",
        "description": (
            "Get the signed-in Customer's own plan, billing cycle, plan start date, price and "
            "invoices (each with a charge type)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "identity": {
                    "type": "string",
                    "description": "The identity assertion from the request, passed unchanged",
                }
            },
            "required": ["identity"],
        },
    }
]


def _p(name: str) -> str:
    return param_name("l3", name)


def package() -> bytes:
    """The handler and the identity verifier it shares with the other data Lambdas."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in (
            "__init__.py",
            "identity.py",
            "account/__init__.py",
            "account/handler.py",
        ):
            z.write(TOOLS_DIR / rel, f"tools/{rel}")
    return buf.getvalue()


class AccountToolsLayer:
    def __init__(self, ssm=None):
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

    def create_lambda(self) -> None:
        with ignore_client_error("EntityAlreadyExists"):
            self.iam.create_role(
                RoleName=LAMBDA_ROLE,
                AssumeRolePolicyDocument=_trust("lambda.amazonaws.com"),
            )
        acct, reg = self.account, self.region
        self.iam.put_role_policy(
            RoleName=LAMBDA_ROLE,
            PolicyName="verity-account-tools",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": "dynamodb:GetItem",
                            "Resource": f"arn:aws:dynamodb:{reg}:{acct}:table/{ACCOUNTS_TABLE}",
                        },
                        {
                            "Effect": "Allow",
                            "Action": "dynamodb:Query",
                            "Resource": f"arn:aws:dynamodb:{reg}:{acct}:table/{INVOICES_TABLE}",
                        },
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
        code = package()
        settings = {
            "Runtime": "python3.12",
            "Role": f"arn:aws:iam::{acct}:role/{LAMBDA_ROLE}",
            "Handler": "tools.account.handler.lambda_handler",
            "Timeout": 30,
            "Environment": {
                "Variables": {
                    "ACCOUNTS_TABLE": ACCOUNTS_TABLE,
                    "INVOICES_TABLE": INVOICES_TABLE,
                    "IDENTITY_KEY_SECRET": IDENTITY_KEY_SECRET,
                }
            },
        }
        for attempt in range(6):
            try:
                try:
                    arn = self.lam.create_function(
                        FunctionName=LAMBDA, Code={"ZipFile": code}, **settings
                    )["FunctionArn"]
                except self.lam.exceptions.ResourceConflictException:
                    self.lam.update_function_code(FunctionName=LAMBDA, ZipFile=code)
                    self.lam.get_waiter("function_updated_v2").wait(FunctionName=LAMBDA)
                    arn = self.lam.update_function_configuration(
                        FunctionName=LAMBDA, **settings
                    )["FunctionArn"]
                break
            except self.lam.exceptions.InvalidParameterValueException:
                if attempt == 5:  # the new role is not assumable yet
                    raise
                time.sleep(10)
        self.lam.get_waiter("function_active_v2").wait(FunctionName=LAMBDA)
        put_param(self.ssm, _p("account_lambda_arn"), arn)

    def delete_lambda(self) -> None:
        with ignore_client_error("ResourceNotFoundException"):
            self.lam.delete_function(FunctionName=LAMBDA)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(
                RoleName=LAMBDA_ROLE, PolicyName="verity-account-tools"
            )
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=LAMBDA_ROLE)
        delete_param(self.ssm, _p("account_lambda_arn"))

    def _gateway_id(self) -> str:
        gateway_id = get_param(self.ssm, _p("gateway_id"))
        if gateway_id is None:
            sys.exit("run provisioning.l3_tool_gateway first")
        return gateway_id

    def create_target(self) -> None:
        gateway_id = self._gateway_id()
        config = {
            "mcp": {
                "lambda": {
                    "lambdaArn": get_param(self.ssm, _p("account_lambda_arn")),
                    "toolSchema": {"inlinePayload": SCHEMA},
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
        if TARGET in existing:
            target_id = existing[TARGET]
            self.control.update_gateway_target(
                gatewayIdentifier=gateway_id,
                targetId=target_id,
                name=TARGET,
                targetConfiguration=config,
                credentialProviderConfigurations=creds,
            )
        else:
            target_id = self.control.create_gateway_target(
                gatewayIdentifier=gateway_id,
                name=TARGET,
                description="Read the signed-in Customer's own plan and invoices",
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
        with ignore_client_error("ResourceNotFoundException"):
            for t in self.control.list_gateway_targets(
                gatewayIdentifier=gateway_id
            ).get("items", []):
                if t["name"] == TARGET:
                    self.control.delete_gateway_target(
                        gatewayIdentifier=gateway_id, targetId=t["targetId"]
                    )
                    wait_until(
                        lambda: (
                            not any(
                                x["name"] == TARGET
                                for x in self.control.list_gateway_targets(
                                    gatewayIdentifier=gateway_id
                                ).get("items", [])
                            )
                        ),
                        "the gateway target to delete",
                        interval=5,
                    )

    def steps(self) -> list[Step]:
        return [
            Step("Account tool Lambda", self.create_lambda, self.delete_lambda),
            Step("Account target", self.create_target, self.delete_target),
        ]


def up(ssm=None) -> None:
    run_create(AccountToolsLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(AccountToolsLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_account_tools up|down")
    {"up": up, "down": down}[action]()
