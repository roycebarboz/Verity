"""Layer 3: the Cognito user pool, the KB tool Lambda and the JWT-authenticated Tool gateway.

    python -m provisioning.l3_tool_gateway up|down

Needs layer 1 first (reads the Knowledge Base ID from SSM). Self sign-up is off: Customers are
created by an administrator. Only the machine client holding the gateway scope may call tools.
"""

import io
import json
import sys
import time
import zipfile
from pathlib import Path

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

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
POOL_NAME = "verity-customers"
RESOURCE_SERVER = "verity-gateway"
SCOPE = f"{RESOURCE_SERVER}/invoke"
M2M_CLIENT = "verity-gateway-m2m"
GATEWAY_NAME = "verity-tool-gateway"
GATEWAY_ROLE = "verity-tool-gateway-role"
LAMBDA_ROLE = "verity-kb-tools-lambda-role"
KB_LAMBDA = "verity-kb-tools"
KB_TARGET = "kb-tools"  # tools are exposed as `kb-tools___<tool>`
SEARCH_KB_SCHEMA = [
    {
        "name": "search_kb",
        "description": (
            "Search the CloudOps knowledge base. Returns the most relevant passages with the "
            "name of the source document each came from."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look up, in plain words"}
            },
            "required": ["query"],
        },
    }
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


class ToolGatewayLayer:
    def __init__(self, ssm=None):
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.cognito = boto3.client("cognito-idp", region_name=self.region)
        self.iam = boto3.client("iam", region_name=self.region)
        self.lam = boto3.client("lambda", region_name=self.region)
        self.control = boto3.client("bedrock-agentcore-control", region_name=self.region)
        self.account = boto3.client("sts", region_name=self.region).get_caller_identity()["Account"]

    # ---- Cognito ----------------------------------------------------------------------------

    def _pool_id(self) -> str | None:
        for page in self.cognito.get_paginator("list_user_pools").paginate(MaxResults=60):
            for pool in page["UserPools"]:
                if pool["Name"] == POOL_NAME:
                    return pool["Id"]
        return None

    def create_user_pool(self) -> None:
        pool_id = self._pool_id()
        if pool_id is None:
            pool_id = self.cognito.create_user_pool(
                PoolName=POOL_NAME,
                AdminCreateUserConfig={"AllowAdminCreateUserOnly": True},  # no self sign-up
                Policies={
                    "PasswordPolicy": {
                        "MinimumLength": 12,
                        "RequireUppercase": True,
                        "RequireLowercase": True,
                        "RequireNumbers": True,
                        "RequireSymbols": True,
                    }
                },
                UsernameAttributes=["email"],
                AutoVerifiedAttributes=["email"],
                Schema=[
                    {
                        "Name": "customer_id",
                        "AttributeDataType": "String",
                        "Mutable": False,
                        "StringAttributeConstraints": {"MinLength": "1", "MaxLength": "50"},
                    }
                ],
            )["UserPool"]["Id"]
        self.pool_id = pool_id
        put_param(self.ssm, _p("user_pool_id"), pool_id)

    def delete_user_pool(self) -> None:
        pool_id = self._pool_id()
        if pool_id is None:
            return
        domain = self.cognito.describe_user_pool(UserPoolId=pool_id)["UserPool"].get("Domain")
        if domain:
            self.cognito.delete_user_pool_domain(Domain=domain, UserPoolId=pool_id)
        self.cognito.delete_user_pool(UserPoolId=pool_id)
        delete_param(self.ssm, _p("user_pool_id"))

    def create_machine_client(self) -> None:
        try:
            self.cognito.describe_resource_server(
                UserPoolId=self.pool_id, Identifier=RESOURCE_SERVER
            )
        except self.cognito.exceptions.ResourceNotFoundException:
            self.cognito.create_resource_server(
                UserPoolId=self.pool_id,
                Identifier=RESOURCE_SERVER,
                Name="Verity Tool gateway",
                Scopes=[{"ScopeName": "invoke", "ScopeDescription": "Call Verity tools"}],
            )
        # The OAuth token endpoint needs a hosted-UI domain. Prefixes are global, so derive it
        # from the pool id.
        domain = f"verity-{self.pool_id.split('_')[-1].lower()}"
        if not self.cognito.describe_user_pool(UserPoolId=self.pool_id)["UserPool"].get("Domain"):
            self.cognito.create_user_pool_domain(Domain=domain, UserPoolId=self.pool_id)
        wait_until(
            lambda: (
                self.cognito.describe_user_pool_domain(Domain=domain)["DomainDescription"].get(
                    "Status"
                )
                == "ACTIVE"
            ),
            "the Cognito domain",
            interval=5,
        )
        client_id = None
        for c in self.cognito.list_user_pool_clients(UserPoolId=self.pool_id, MaxResults=60)[
            "UserPoolClients"
        ]:
            if c["ClientName"] == M2M_CLIENT:
                client_id = c["ClientId"]
        if client_id is None:
            client_id = self.cognito.create_user_pool_client(
                UserPoolId=self.pool_id,
                ClientName=M2M_CLIENT,
                GenerateSecret=True,
                AllowedOAuthFlowsUserPoolClient=True,
                AllowedOAuthFlows=["client_credentials"],
                AllowedOAuthScopes=[SCOPE],
                SupportedIdentityProviders=["COGNITO"],
            )["UserPoolClient"]["ClientId"]
        self.client_id = client_id
        put_param(self.ssm, _p("gateway_client_id"), client_id)
        put_param(self.ssm, _p("gateway_scope"), SCOPE)
        put_param(
            self.ssm,
            _p("token_endpoint"),
            f"https://{domain}.auth.{self.region}.amazoncognito.com/oauth2/token",
        )

    def delete_machine_client(self) -> None:
        for name in ("gateway_client_id", "gateway_scope", "token_endpoint"):
            delete_param(self.ssm, _p(name))  # the pool teardown removes the client itself

    # ---- KB tool Lambda ---------------------------------------------------------------------

    def create_lambda(self) -> None:
        try:
            self.iam.create_role(
                RoleName=LAMBDA_ROLE, AssumeRolePolicyDocument=_trust("lambda.amazonaws.com")
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "EntityAlreadyExists":
                raise
        kb_id = get_param(self.ssm, param_name("l1", "kb_id"))
        if kb_id is None:
            raise RuntimeError("no Knowledge Base in SSM: run provisioning.l1_knowledge_base up")
        self.iam.put_role_policy(
            RoleName=LAMBDA_ROLE,
            PolicyName="verity-kb-tools",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": ["bedrock:Retrieve"],
                            "Resource": (
                                f"arn:aws:bedrock:{self.region}:{self.account}"
                                f":knowledge-base/{kb_id}"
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
            z.write(TOOLS_DIR / "kb" / "handler.py", "handler.py")
        role_arn = f"arn:aws:iam::{self.account}:role/{LAMBDA_ROLE}"
        settings = {
            "Runtime": "python3.12",
            "Role": role_arn,
            "Handler": "handler.lambda_handler",
            "Timeout": 30,
            "Environment": {"Variables": {"KB_ID": kb_id}},
        }
        for attempt in range(6):
            try:
                try:
                    arn = self.lam.create_function(
                        FunctionName=KB_LAMBDA, Code={"ZipFile": buf.getvalue()}, **settings
                    )["FunctionArn"]
                except self.lam.exceptions.ResourceConflictException:
                    self.lam.update_function_code(FunctionName=KB_LAMBDA, ZipFile=buf.getvalue())
                    self.lam.get_waiter("function_updated_v2").wait(FunctionName=KB_LAMBDA)
                    arn = self.lam.update_function_configuration(
                        FunctionName=KB_LAMBDA, **settings
                    )["FunctionArn"]
                break
            except self.lam.exceptions.InvalidParameterValueException:
                if attempt == 5:  # the new role is not assumable yet
                    raise
                time.sleep(10)
        self.lam.get_waiter("function_active_v2").wait(FunctionName=KB_LAMBDA)
        self.lambda_arn = arn
        put_param(self.ssm, _p("kb_lambda_arn"), arn)

    def delete_lambda(self) -> None:
        with ignore_client_error("ResourceNotFoundException"):
            self.lam.delete_function(FunctionName=KB_LAMBDA)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(RoleName=LAMBDA_ROLE, PolicyName="verity-kb-tools")
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=LAMBDA_ROLE)
        delete_param(self.ssm, _p("kb_lambda_arn"))

    # ---- Gateway ----------------------------------------------------------------------------

    def _gateway_id(self) -> str | None:
        for gw in self.control.list_gateways().get("items", []):
            if gw["name"] == GATEWAY_NAME:
                return gw["gatewayId"]
        return None

    def create_gateway(self) -> None:
        role_arn = f"arn:aws:iam::{self.account}:role/{GATEWAY_ROLE}"
        try:
            self.iam.create_role(
                RoleName=GATEWAY_ROLE,
                AssumeRolePolicyDocument=_trust("bedrock-agentcore.amazonaws.com"),
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "EntityAlreadyExists":
                raise
        self.iam.put_role_policy(
            RoleName=GATEWAY_ROLE,
            PolicyName="invoke-verity-tools",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": "lambda:InvokeFunction",
                            # later layers add their tool Lambdas under the same prefix
                            "Resource": [
                                f"arn:aws:lambda:{self.region}:{self.account}"
                                ":function:verity-*-tools",
                                f"arn:aws:lambda:{self.region}:{self.account}"
                                ":function:verity-*-interceptor",
                            ],
                        }
                    ],
                }
            ),
        )
        time.sleep(10)  # IAM propagation
        authorizer = {
            "customJWTAuthorizer": {
                "discoveryUrl": (
                    f"https://cognito-idp.{self.region}.amazonaws.com/{self.pool_id}"
                    "/.well-known/openid-configuration"
                ),
                "allowedClients": [self.client_id],
                "allowedScopes": [SCOPE],
            }
        }
        gateway_id = self._gateway_id()
        if gateway_id is None:
            gateway_id = self.control.create_gateway(
                name=GATEWAY_NAME,
                description="Verity Tool gateway: the only way agents reach data tools",
                roleArn=role_arn,
                protocolType="MCP",
                authorizerType="CUSTOM_JWT",
                authorizerConfiguration=authorizer,
            )["gatewayId"]
        else:
            # keep the interceptors a later layer attached (the API rejects an empty list)
            interceptors = self.control.get_gateway(gatewayIdentifier=gateway_id).get(
                "interceptorConfigurations", []
            )
            self.control.update_gateway(
                gatewayIdentifier=gateway_id,
                **({"interceptorConfigurations": interceptors} if interceptors else {}),
                name=GATEWAY_NAME,
                roleArn=role_arn,
                protocolType="MCP",
                authorizerType="CUSTOM_JWT",
                authorizerConfiguration=authorizer,
            )

        def ready() -> bool:
            status = self.control.get_gateway(gatewayIdentifier=gateway_id)["status"]
            if status in ("FAILED", "UPDATE_UNSUCCESSFUL", "DELETING"):
                raise RuntimeError(f"gateway entered {status}")
            return status == "READY"

        wait_until(ready, "the gateway", interval=5)
        url = self.control.get_gateway(gatewayIdentifier=gateway_id)["gatewayUrl"]
        if not url.rstrip("/").endswith("/mcp"):
            url = url.rstrip("/") + "/mcp"  # the endpoint that accepts JSON-RPC
        self.gateway_id = gateway_id
        put_param(self.ssm, _p("gateway_id"), gateway_id)
        put_param(self.ssm, _p("gateway_url"), url)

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
            self.iam.delete_role_policy(RoleName=GATEWAY_ROLE, PolicyName="invoke-verity-tools")
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=GATEWAY_ROLE)
        for name in ("gateway_id", "gateway_url"):
            delete_param(self.ssm, _p(name))

    def create_kb_target(self) -> None:
        config = {
            "mcp": {
                "lambda": {
                    "lambdaArn": self.lambda_arn,
                    "toolSchema": {"inlinePayload": SEARCH_KB_SCHEMA},
                }
            }
        }
        creds = [{"credentialProviderType": "GATEWAY_IAM_ROLE"}]
        existing = {
            t["name"]: t["targetId"]
            for t in self.control.list_gateway_targets(gatewayIdentifier=self.gateway_id).get(
                "items", []
            )
        }
        if KB_TARGET in existing:
            target_id = existing[KB_TARGET]
            self.control.update_gateway_target(
                gatewayIdentifier=self.gateway_id,
                targetId=target_id,
                name=KB_TARGET,
                targetConfiguration=config,
                credentialProviderConfigurations=creds,
            )
        else:
            target_id = self.control.create_gateway_target(
                gatewayIdentifier=self.gateway_id,
                name=KB_TARGET,
                description="Search the CloudOps knowledge base",
                targetConfiguration=config,
                credentialProviderConfigurations=creds,
            )["targetId"]

        def ready() -> bool:
            status = self.control.get_gateway_target(
                gatewayIdentifier=self.gateway_id, targetId=target_id
            )["status"]
            if status in ("FAILED", "UPDATE_UNSUCCESSFUL"):
                raise RuntimeError(f"gateway target entered {status}")
            return status == "READY"

        wait_until(ready, "the gateway target", interval=5)

    def steps(self) -> list[Step]:
        return [
            Step("user pool", self.create_user_pool, self.delete_user_pool),
            Step("machine client", self.create_machine_client, self.delete_machine_client),
            Step("KB tool Lambda", self.create_lambda, self.delete_lambda),
            # deleting the gateway also removes its targets
            Step("gateway", self.create_gateway, self.delete_gateway),
            Step("KB target", self.create_kb_target, lambda: None),
        ]


def up(ssm=None) -> None:
    run_create(ToolGatewayLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(ToolGatewayLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_tool_gateway up|down")
    {"up": up, "down": down}[action]()
