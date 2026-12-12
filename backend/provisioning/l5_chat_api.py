"""Layer 5: Customer logins, the streaming Chat Lambda and the API Gateway in front of it.

    VERITY_DEMO_PASSWORD=... python -m provisioning.l5_chat_api up|down

Needs l1_accounts (the identity key and the Conversations table), l3_tool_gateway (the user pool) and l3_harness. There is
no sign-up path: the three seeded Customers are created by this script, each with a
`customer_id` attribute. API Gateway verifies the Cognito token, then the Lambda streams the
Harness's reply back as Server-Sent Events.
"""

import io
import json
import os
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
)
from provisioning.customers import CONVERSATIONS_TABLE, IDENTITY_KEY_SECRET, SEED_CUSTOMERS

CHAT_DIR = Path(__file__).resolve().parent.parent.parent / "chat_api"
WEB_CLIENT = "verity-web"
LAMBDA_NAME = "verity-chat-api"
LAMBDA_ROLE = "verity-chat-api-lambda-role"
API_NAME = "verity-chat-api"
STAGE = "prod"
PASSWORD_ENV = "VERITY_DEMO_PASSWORD"


def _p(name: str) -> str:
    return param_name("l5", name)


def package_lambda() -> bytes:
    """The handler plus its production node_modules (the runtime's SDK may predate Harness)."""
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("package.json", "package-lock.json"):
            if (CHAT_DIR / name).exists():
                (Path(tmp) / name).write_bytes((CHAT_DIR / name).read_bytes())
        subprocess.run(
            ["npm", "install", "--omit=dev", "--silent"], cwd=tmp, check=True
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for path in Path(tmp).rglob("*"):
                if path.is_file():
                    z.write(path, path.relative_to(tmp))
            for name in ("index.mjs", "chat.mjs"):
                z.write(CHAT_DIR / name, name)
        return buf.getvalue()


class ChatApiLayer:
    def __init__(self, ssm=None):
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.cognito = boto3.client("cognito-idp", region_name=self.region)
        self.iam = boto3.client("iam", region_name=self.region)
        self.lam = boto3.client("lambda", region_name=self.region)
        self.apigw = boto3.client("apigateway", region_name=self.region)
        self.account = boto3.client(
            "sts", region_name=self.region
        ).get_caller_identity()["Account"]

    def _pool_id(self) -> str:
        pool_id = get_param(self.ssm, param_name("l3", "user_pool_id"))
        if pool_id is None:
            raise RuntimeError(
                "no user pool in SSM: run provisioning.l3_tool_gateway up"
            )
        return pool_id

    # ---- Cognito: browser client and seeded Customers ---------------------------------------

    def create_web_client(self) -> None:
        pool_id = self._pool_id()
        client_id = None
        for c in self.cognito.list_user_pool_clients(UserPoolId=pool_id, MaxResults=60)[
            "UserPoolClients"
        ]:
            if c["ClientName"] == WEB_CLIENT:
                client_id = c["ClientId"]
        if client_id is None:
            client_id = self.cognito.create_user_pool_client(
                UserPoolId=pool_id,
                ClientName=WEB_CLIENT,
                GenerateSecret=False,  # a browser can't keep one
                ExplicitAuthFlows=["ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
                PreventUserExistenceErrors="ENABLED",
            )["UserPoolClient"]["ClientId"]
        put_param(self.ssm, _p("web_client_id"), client_id)

    def delete_web_client(self) -> None:
        pool_id = get_param(self.ssm, param_name("l3", "user_pool_id"))
        client_id = get_param(self.ssm, _p("web_client_id"))
        if pool_id and client_id:
            with ignore_client_error("ResourceNotFoundException"):
                self.cognito.delete_user_pool_client(
                    UserPoolId=pool_id, ClientId=client_id
                )
        delete_param(self.ssm, _p("web_client_id"))

    def create_customers(self) -> None:
        password = os.environ.get(PASSWORD_ENV)
        if not password:
            raise RuntimeError(
                f"set {PASSWORD_ENV}: the password the seeded Customers sign in with"
            )
        pool_id = self._pool_id()
        for c in SEED_CUSTOMERS:
            with ignore_client_error("UsernameExistsException"):
                self.cognito.admin_create_user(
                    UserPoolId=pool_id,
                    Username=c.email,
                    UserAttributes=[
                        {"Name": "email", "Value": c.email},
                        {"Name": "email_verified", "Value": "true"},
                        {"Name": "custom:customer_id", "Value": c.customer_id},
                    ],
                    MessageAction="SUPPRESS",
                )
            self.cognito.admin_set_user_password(
                UserPoolId=pool_id, Username=c.email, Password=password, Permanent=True
            )

    def delete_customers(self) -> None:
        pool_id = get_param(self.ssm, param_name("l3", "user_pool_id"))
        if pool_id is None:
            return
        for c in SEED_CUSTOMERS:
            with ignore_client_error(
                "UserNotFoundException", "ResourceNotFoundException"
            ):
                self.cognito.admin_delete_user(UserPoolId=pool_id, Username=c.email)

    # ---- Chat Lambda ------------------------------------------------------------------------

    def create_lambda(self) -> None:
        harness_arn = get_param(self.ssm, param_name("l3", "harness_arn"))
        if harness_arn is None:
            raise RuntimeError("no Harness in SSM: run provisioning.l3_harness up")
        acct = self.account
        created = False
        try:
            self.iam.create_role(
                RoleName=LAMBDA_ROLE,
                AssumeRolePolicyDocument=json.dumps(
                    {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Effect": "Allow",
                                "Principal": {"Service": "lambda.amazonaws.com"},
                                "Action": "sts:AssumeRole",
                            }
                        ],
                    }
                ),
            )
            created = True
        except self.iam.exceptions.EntityAlreadyExistsException:
            pass
        self.iam.put_role_policy(
            RoleName=LAMBDA_ROLE,
            PolicyName="verity-chat-api",
            PolicyDocument=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": [
                                "bedrock-agentcore:InvokeHarness",
                                "bedrock-agentcore:InvokeAgentRuntime",
                            ],
                            "Resource": [harness_arn, f"{harness_arn}/*"],
                        },
                        {
                            "Effect": "Allow",
                            "Action": "secretsmanager:GetSecretValue",
                            "Resource": (
                                f"arn:aws:secretsmanager:{self.region}:{acct}"
                                f":secret:{IDENTITY_KEY_SECRET}-*"
                            ),
                        },
                        {
                            "Effect": "Allow",
                            "Action": "dynamodb:GetItem",
                            "Resource": (
                                f"arn:aws:dynamodb:{self.region}:{acct}"
                                f":table/{CONVERSATIONS_TABLE}"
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
        if created:
            time.sleep(10)  # IAM propagation
        code = package_lambda()
        settings = {
            "Runtime": "nodejs22.x",
            "Role": f"arn:aws:iam::{acct}:role/{LAMBDA_ROLE}",
            "Handler": "index.handler",
            "Timeout": 300,  # the Harness may delegate to several specialists
            "MemorySize": 256,
            "Environment": {
                "Variables": {
                    "HARNESS_ARN": harness_arn,
                    "IDENTITY_KEY_SECRET": IDENTITY_KEY_SECRET,
                    "CONVERSATIONS_TABLE": CONVERSATIONS_TABLE,
                }
            },
        }
        for attempt in range(6):
            try:
                try:
                    arn = self.lam.create_function(
                        FunctionName=LAMBDA_NAME, Code={"ZipFile": code}, **settings
                    )["FunctionArn"]
                except self.lam.exceptions.ResourceConflictException:
                    self.lam.update_function_code(
                        FunctionName=LAMBDA_NAME, ZipFile=code
                    )
                    self.lam.get_waiter("function_updated_v2").wait(
                        FunctionName=LAMBDA_NAME
                    )
                    arn = self.lam.update_function_configuration(
                        FunctionName=LAMBDA_NAME, **settings
                    )["FunctionArn"]
                break
            except self.lam.exceptions.InvalidParameterValueException:
                if attempt == 5:  # the new role is not assumable yet
                    raise
                time.sleep(10)
        self.lam.get_waiter("function_active_v2").wait(FunctionName=LAMBDA_NAME)
        put_param(self.ssm, _p("chat_lambda_arn"), arn)

    def delete_lambda(self) -> None:
        with ignore_client_error("ResourceNotFoundException"):
            self.lam.delete_function(FunctionName=LAMBDA_NAME)
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(
                RoleName=LAMBDA_ROLE, PolicyName="verity-chat-api"
            )
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=LAMBDA_ROLE)
        delete_param(self.ssm, _p("chat_lambda_arn"))

    # ---- API Gateway ------------------------------------------------------------------------

    def _api_id(self) -> str | None:
        for page in self.apigw.get_paginator("get_rest_apis").paginate():
            for api in page["items"]:
                if api["name"] == API_NAME:
                    return api["id"]
        return None

    def create_api(self) -> None:
        pool_id = self._pool_id()
        lambda_arn = get_param(self.ssm, _p("chat_lambda_arn"))
        reg, acct = self.region, self.account
        api_id = self._api_id()
        if api_id is None:
            api_id = self.apigw.create_rest_api(
                name=API_NAME, endpointConfiguration={"types": ["REGIONAL"]}
            )["id"]
        root = next(
            r["id"]
            for r in self.apigw.get_resources(restApiId=api_id)["items"]
            if r["path"] == "/"
        )
        chat = next(
            (
                r["id"]
                for r in self.apigw.get_resources(restApiId=api_id)["items"]
                if r["path"] == "/chat"
            ),
            None,
        )
        if chat is None:
            chat = self.apigw.create_resource(
                restApiId=api_id, parentId=root, pathPart="chat"
            )["id"]
        authorizer = next(
            (
                a["id"]
                for a in self.apigw.get_authorizers(restApiId=api_id)["items"]
                if a["name"] == "cognito"
            ),
            None,
        )
        if authorizer is None:
            authorizer = self.apigw.create_authorizer(
                restApiId=api_id,
                name="cognito",
                type="COGNITO_USER_POOLS",
                providerARNs=[f"arn:aws:cognito-idp:{reg}:{acct}:userpool/{pool_id}"],
                identitySource="method.request.header.Authorization",
            )["id"]

        # Re-running replaces the methods so the API always matches this script.
        for http_method in ("POST", "OPTIONS"):
            with ignore_client_error("NotFoundException"):
                self.apigw.delete_method(
                    restApiId=api_id, resourceId=chat, httpMethod=http_method
                )
        self.apigw.put_method(
            restApiId=api_id,
            resourceId=chat,
            httpMethod="POST",
            authorizationType="COGNITO_USER_POOLS",
            authorizerId=authorizer,
        )
        self.apigw.put_integration(
            restApiId=api_id,
            resourceId=chat,
            httpMethod="POST",
            type="AWS_PROXY",
            integrationHttpMethod="POST",
            uri=(
                f"arn:aws:apigateway:{reg}:lambda:path/2021-11-15/functions/"
                f"{lambda_arn}/response-streaming-invocations"
            ),
            responseTransferMode="STREAM",
            timeoutInMillis=300_000,
        )
        # Browsers preflight the cross-origin POST; the answer is a mock, no Lambda call.
        self.apigw.put_method(
            restApiId=api_id,
            resourceId=chat,
            httpMethod="OPTIONS",
            authorizationType="NONE",
        )
        self.apigw.put_integration(
            restApiId=api_id,
            resourceId=chat,
            httpMethod="OPTIONS",
            type="MOCK",
            requestTemplates={"application/json": '{"statusCode": 200}'},
        )
        self.apigw.put_method_response(
            restApiId=api_id,
            resourceId=chat,
            httpMethod="OPTIONS",
            statusCode="200",
            responseParameters={
                f"method.response.header.Access-Control-Allow-{h}": False
                for h in ("Origin", "Headers", "Methods")
            },
        )
        self.apigw.put_integration_response(
            restApiId=api_id,
            resourceId=chat,
            httpMethod="OPTIONS",
            statusCode="200",
            responseParameters={
                "method.response.header.Access-Control-Allow-Origin": "'*'",
                "method.response.header.Access-Control-Allow-Headers": "'Authorization,Content-Type'",
                "method.response.header.Access-Control-Allow-Methods": "'POST,OPTIONS'",
            },
        )
        # A 401 from the authorizer carries no CORS headers by default; add them so the browser
        # can read the status and show the expired-session message.
        for gateway_response in ("UNAUTHORIZED", "EXPIRED_TOKEN", "DEFAULT_4XX"):
            self.apigw.put_gateway_response(
                restApiId=api_id,
                responseType=gateway_response,
                responseParameters={
                    "gatewayresponse.header.Access-Control-Allow-Origin": "'*'",
                    "gatewayresponse.header.Access-Control-Allow-Headers": "'Authorization,Content-Type'",
                },
            )
        with ignore_client_error("ResourceConflictException"):
            self.lam.add_permission(
                FunctionName=LAMBDA_NAME,
                StatementId="verity-chat-api-invoke",
                Action="lambda:InvokeFunction",
                Principal="apigateway.amazonaws.com",
                SourceArn=f"arn:aws:execute-api:{reg}:{acct}:{api_id}/*/POST/chat",
            )
        self.apigw.create_deployment(restApiId=api_id, stageName=STAGE)
        put_param(self.ssm, _p("api_id"), api_id)
        put_param(
            self.ssm,
            _p("api_url"),
            f"https://{api_id}.execute-api.{reg}.amazonaws.com/{STAGE}",
        )

    def delete_api(self) -> None:
        api_id = self._api_id()
        if api_id is not None:
            self.apigw.delete_rest_api(restApiId=api_id)
        for name in ("api_id", "api_url"):
            delete_param(self.ssm, _p(name))

    def steps(self) -> list[Step]:
        return [
            Step("web client", self.create_web_client, self.delete_web_client),
            Step("seeded Customers", self.create_customers, self.delete_customers),
            Step("Chat Lambda", self.create_lambda, self.delete_lambda),
            Step("Chat API", self.create_api, self.delete_api),
        ]


def up(ssm=None) -> None:
    run_create(ChatApiLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(ChatApiLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l5_chat_api up|down")
    {"up": up, "down": down}[action]()
