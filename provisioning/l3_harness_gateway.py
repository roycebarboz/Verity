"""Layer 3: the Registry Lambda and the IAM-authenticated gateway the Harness reaches it through.

    python -m provisioning.l3_harness_gateway up|down

Needs l3_registry first. The Harness (SigV4) is the only caller of this gateway; it exposes just
`search_agents` and `invoke_agent`. Tear down l3_harness before this.
"""

import io
import json
import subprocess
import sys
import tempfile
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
from provisioning.l3_registry import registry_id_param

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
LAMBDA_NAME = "verity-registry-tools"  # matches the gateway role's `verity-*-tools` grant
LAMBDA_ROLE = "verity-registry-tools-lambda-role"
GATEWAY_NAME = "verity-harness-gateway"
GATEWAY_ROLE = "verity-harness-gateway-role"
TARGET = "registry-tools"  # tools are exposed as `registry-tools___<tool>`
TOOL_SCHEMA = [
    {
        "name": "search_agents",
        "description": (
            "Search the Agent registry for specialist agents by what they do. Returns each "
            "agent's name, description and agentRuntimeArn, which invoke_agent needs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "search_query": {
                    "type": "string",
                    "description": "What you need help with, in plain words",
                }
            },
            "required": ["search_query"],
        },
    },
    {
        "name": "invoke_agent",
        "description": (
            "Send a message to a specialist agent found with search_agents and return its answer."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_runtime_arn": {
                    "type": "string",
                    "description": "The agentRuntimeArn from search_agents",
                },
                "message": {"type": "string", "description": "The request, in plain words"},
            },
            "required": ["agent_runtime_arn", "message"],
        },
    },
]


def _p(name: str) -> str:
    return param_name("l3", name)


def _trust(service: str) -> str:
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": service},
                    "Action": "sts:AssumeRole",
                }
            ],
        }
    )


def package_lambda() -> bytes:
    """handler.py plus a current boto3: the Lambda runtime's own may predate the registry API."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "boto3", "-t", tmp, "-q"], check=True
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for path in Path(tmp).rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    z.write(path, path.relative_to(tmp))
            z.write(TOOLS_DIR / "registry" / "handler.py", "handler.py")
        return buf.getvalue()


# The Chat API sends the Customer's identity assertion as baggage; the Gateway hands that
# header to the Registry Lambda, so the model never reads or copies the assertion. The W3C
# trace context goes the same way so a specialist's spans join the Harness's trace.
METADATA = {"allowedRequestHeaders": ["baggage", "traceparent", "tracestate"]}


class HarnessGatewayLayer:
    def __init__(self, ssm=None):
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.iam = boto3.client("iam", region_name=self.region)
        self.lam = boto3.client("lambda", region_name=self.region)
        self.control = boto3.client("bedrock-agentcore-control", region_name=self.region)
        self.account = boto3.client("sts", region_name=self.region).get_caller_identity()["Account"]

    # ---- Lambda -----------------------------------------------------------------------------

    def create_lambda(self) -> None:
        registry_id = get_param(self.ssm, registry_id_param())
        if registry_id is None:
            raise RuntimeError("no registry in SSM: run provisioning.l3_registry up")
        reg, acct = self.region, self.account
        created = False
        try:
            self.iam.create_role(
                RoleName=LAMBDA_ROLE, AssumeRolePolicyDocument=_trust("lambda.amazonaws.com")
            )
            created = True
        except self.iam.exceptions.EntityAlreadyExistsException:
            pass
        self.iam.put_role_policy(
            RoleName=LAMBDA_ROLE,
            PolicyName="verity-registry-tools",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": ["agent-registry:SearchDiscoverableRegistryRecords"],
                            "Resource": f"arn:aws:agent-registry:{reg}:{acct}:*",
                        },
                        {
                            "Effect": "Allow",
                            "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
                            "Resource": f"arn:aws:bedrock-agentcore:{reg}:{acct}:runtime/*",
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
        if created:
            time.sleep(10)  # IAM propagation
        code = package_lambda()
        settings = {
            "Runtime": "python3.12",
            "Role": f"arn:aws:iam::{acct}:role/{LAMBDA_ROLE}",
            "Handler": "handler.lambda_handler",
            "Timeout": 120,  # a specialist can take a while to answer
            "MemorySize": 256,
            "Environment": {"Variables": {"REGISTRY_ID": registry_id}},
        }
        for attempt in range(6):
            try:
                try:
                    arn = self.lam.create_function(
                        FunctionName=LAMBDA_NAME, Code={"ZipFile": code}, **settings
                    )["FunctionArn"]
                except self.lam.exceptions.ResourceConflictException:
                    self.lam.update_function_code(FunctionName=LAMBDA_NAME, ZipFile=code)
                    self.lam.get_waiter("function_updated_v2").wait(FunctionName=LAMBDA_NAME)
                    arn = self.lam.update_function_configuration(
                        FunctionName=LAMBDA_NAME, **settings
                    )["FunctionArn"]
                break
            except self.lam.exceptions.InvalidParameterValueException:
                if attempt == 5:  # the new role is not assumable yet
                    raise
                time.sleep(10)
        self.lam.get_waiter("function_active_v2").wait(FunctionName=LAMBDA_NAME)
        put_param(self.ssm, _p("registry_lambda_arn"), arn)

    def delete_lambda(self) -> None:
        with ignore_client_error("ResourceNotFoundException"):
            self.lam.delete_function(FunctionName=LAMBDA_NAME)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(RoleName=LAMBDA_ROLE, PolicyName="verity-registry-tools")
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=LAMBDA_ROLE)
        delete_param(self.ssm, _p("registry_lambda_arn"))

    # ---- gateway ----------------------------------------------------------------------------

    def _gateway_id(self) -> str | None:
        for gw in self.control.list_gateways().get("items", []):
            if gw["name"] == GATEWAY_NAME:
                return gw["gatewayId"]
        return None

    def create_gateway(self) -> None:
        created = False
        try:
            self.iam.create_role(
                RoleName=GATEWAY_ROLE,
                AssumeRolePolicyDocument=_trust("bedrock-agentcore.amazonaws.com"),
            )
            created = True
        except self.iam.exceptions.EntityAlreadyExistsException:
            pass
        self.iam.put_role_policy(
            RoleName=GATEWAY_ROLE,
            PolicyName="invoke-registry-tools",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": "lambda:InvokeFunction",
                            "Resource": (
                                f"arn:aws:lambda:{self.region}:{self.account}"
                                f":function:{LAMBDA_NAME}"
                            ),
                        }
                    ],
                }
            ),
        )
        if created:
            time.sleep(10)  # IAM propagation
        role_arn = f"arn:aws:iam::{self.account}:role/{GATEWAY_ROLE}"
        gateway_id = self._gateway_id()
        if gateway_id is None:
            gateway_id = self.control.create_gateway(
                name=GATEWAY_NAME,
                description="Verity Harness gateway: registry search and invoke, IAM only",
                roleArn=role_arn,
                protocolType="MCP",
                authorizerType="AWS_IAM",
            )["gatewayId"]

        def ready() -> bool:
            status = self.control.get_gateway(gatewayIdentifier=gateway_id)["status"]
            if status in ("FAILED", "UPDATE_UNSUCCESSFUL", "DELETING"):
                raise RuntimeError(f"gateway entered {status}")
            return status == "READY"

        wait_until(ready, "the Harness gateway", interval=5)
        arn = self.control.get_gateway(gatewayIdentifier=gateway_id)["gatewayArn"]
        put_param(self.ssm, _p("harness_gateway_id"), gateway_id)
        put_param(self.ssm, _p("harness_gateway_arn"), arn)

    def delete_gateway(self) -> None:
        gateway_id = self._gateway_id()
        if gateway_id:
            for target in self.control.list_gateway_targets(gatewayIdentifier=gateway_id).get(
                "items", []
            ):
                self.control.delete_gateway_target(
                    gatewayIdentifier=gateway_id, targetId=target["targetId"]
                )
            wait_until(
                lambda: (
                    not self.control.list_gateway_targets(gatewayIdentifier=gateway_id).get("items")
                ),
                "the gateway targets to delete",
                interval=5,
            )
            self.control.delete_gateway(gatewayIdentifier=gateway_id)
            wait_until(lambda: self._gateway_id() is None, "the gateway to delete", interval=5)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(RoleName=GATEWAY_ROLE, PolicyName="invoke-registry-tools")
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=GATEWAY_ROLE)
        for name in ("harness_gateway_id", "harness_gateway_arn"):
            delete_param(self.ssm, _p(name))

    def create_target(self) -> None:
        gateway_id = get_param(self.ssm, _p("harness_gateway_id"))
        lambda_arn = get_param(self.ssm, _p("registry_lambda_arn"))
        config = {
            "mcp": {
                "lambda": {"lambdaArn": lambda_arn, "toolSchema": {"inlinePayload": TOOL_SCHEMA}}
            }
        }
        creds = [{"credentialProviderType": "GATEWAY_IAM_ROLE"}]
        existing = {
            t["name"]: t["targetId"]
            for t in self.control.list_gateway_targets(gatewayIdentifier=gateway_id).get(
                "items", []
            )
        }
        if TARGET in existing:
            target_id = existing[TARGET]
            self.control.update_gateway_target(
                gatewayIdentifier=gateway_id,
                targetId=target_id,
                name=TARGET,
                targetConfiguration=config,
                credentialProviderConfigurations=creds,
                metadataConfiguration=METADATA,
            )
        else:
            target_id = self.control.create_gateway_target(
                gatewayIdentifier=gateway_id,
                name=TARGET,
                description="Search the Agent registry and invoke specialist agents",
                targetConfiguration=config,
                credentialProviderConfigurations=creds,
                metadataConfiguration=METADATA,
            )["targetId"]

        def ready() -> bool:
            status = self.control.get_gateway_target(
                gatewayIdentifier=gateway_id, targetId=target_id
            )["status"]
            if status in ("FAILED", "UPDATE_UNSUCCESSFUL"):
                raise RuntimeError(f"gateway target entered {status}")
            return status == "READY"

        wait_until(ready, "the gateway target", interval=5)

    def steps(self) -> list[Step]:
        return [
            Step("Registry Lambda", self.create_lambda, self.delete_lambda),
            # deleting the gateway also removes its target
            Step("Harness gateway", self.create_gateway, self.delete_gateway),
            Step("registry target", self.create_target, lambda: None),
        ]


def up(ssm=None) -> None:
    run_create(HarnessGatewayLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(HarnessGatewayLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_harness_gateway up|down")
    {"up": up, "down": down}[action]()
