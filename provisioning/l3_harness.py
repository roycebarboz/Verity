"""Layer 3: AgentCore Memory and the Harness, the only orchestrator.

    python -m provisioning.l3_harness up|down

Needs, in order: l2_inference, l6_datadog, l7_config_bundle, l3_registry, the specialists and
l3_harness_gateway. The Harness prompt is read from the Config bundle when this runs, so after
promoting a prompt (editing `prompts/active.json` and re-running l7_config_bundle) re-run this to
roll it onto the Harness. OTLP trace export to Datadog is on only while the `otlp_traces` SSM
flag is true.
"""

import json
import sys
import time

import boto3

from agents.specialist.config import BUNDLE_BRANCH, bundle_id_param
from provisioning.common import (
    Step,
    delete_param,
    flag_enabled,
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
from provisioning.l2_inference import harness_model_param
from provisioning.l6_datadog import DD_SECRET, DEFAULT_SITE, site_param

HARNESS_NAME = "verity_harness"
MEMORY_NAME = "verity_agent_memory"
ROLE = "verity-harness-role"
OTEL_SERVICE = "verity-harness"
MEMORY_EVENT_EXPIRY_DAYS = 30


def _p(name: str) -> str:
    return param_name("l3", name)


def otlp_environment(dd_api_key: str, dd_site: str) -> dict[str, str]:
    """Env vars that make the Harness's ADOT distro send traces straight to Datadog."""
    return {
        "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL": "http/protobuf",  # the intake rejects gRPC
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": f"https://trace.agent.{dd_site}/v1/traces",
        # dd-ml-app puts the Harness in the specialists' LLM Observability app ("verity");
        # without it the app defaults to the service name. It appears in Datadog's OTel
        # examples but is not otherwise documented.
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS": (
            f"dd-api-key={dd_api_key},compute_stats=true,dd-otlp-source=llmobs,dd-ml-app=verity"
        ),
        "OTEL_SEMCONV_STABILITY_OPT_IN": "gen_ai_latest_experimental",
        "OTEL_SERVICE_NAME": OTEL_SERVICE,
        "OTEL_RESOURCE_ATTRIBUTES": "deployment.environment=dev,deployment.environment.name=dev",
    }


def memory_strategies() -> list[dict]:
    """Long-term memory, every namespace scoped by actorId so Customers never share records."""
    return [
        {
            "summaryMemoryStrategy": {
                "name": "session_summary",
                "description": "Summarizes each Conversation",
                "namespaceTemplates": ["summaries/{actorId}/{sessionId}"],
            }
        },
        {
            "userPreferenceMemoryStrategy": {
                "name": "user_preferences",
                "description": "Extracts preferences the Customer states",
                "namespaceTemplates": ["preferences/{actorId}"],
            }
        },
        {
            "semanticMemoryStrategy": {
                "name": "semantic_facts",
                "description": "Extracts facts the Customer states",
                "namespaceTemplates": ["facts/{actorId}"],
            }
        },
    ]


class HarnessLayer:
    def __init__(self, ssm=None):
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.iam = boto3.client("iam", region_name=self.region)
        self.control = boto3.client("bedrock-agentcore-control", region_name=self.region)
        self.secrets = boto3.client("secretsmanager", region_name=self.region)
        self.account = boto3.client("sts", region_name=self.region).get_caller_identity()["Account"]

    # ---- role -------------------------------------------------------------------------------

    def create_role(self) -> None:
        reg, acct = self.region, self.account
        gateway_arn = get_param(self.ssm, _p("harness_gateway_arn"))
        if gateway_arn is None:
            raise RuntimeError("no Harness gateway in SSM: run provisioning.l3_harness_gateway up")
        trust = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {
                        "Service": ["bedrock-agentcore.amazonaws.com", "bedrock.amazonaws.com"]
                    },
                    "Action": "sts:AssumeRole",
                    "Condition": {"StringEquals": {"aws:SourceAccount": acct}},
                }
            ],
        }
        created = False
        try:
            self.iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust))
            created = True
        except self.iam.exceptions.EntityAlreadyExistsException:
            self.iam.update_assume_role_policy(RoleName=ROLE, PolicyDocument=json.dumps(trust))
        agentcore = f"arn:aws:bedrock-agentcore:{reg}:{acct}"
        statements = [
            {
                "Sid": "Models",
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                "Resource": [
                    "arn:aws:bedrock:*::foundation-model/*",
                    f"arn:aws:bedrock:*:{acct}:inference-profile/*",
                ],
            },
            {
                "Sid": "EcrPublicImage",
                "Effect": "Allow",
                "Action": ["ecr-public:GetAuthorizationToken", "sts:GetServiceBearerToken"],
                "Resource": "*",
            },
            {
                "Sid": "Metrics",
                "Effect": "Allow",
                "Action": "cloudwatch:PutMetricData",
                "Resource": "*",
                "Condition": {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}},
            },
            {
                "Sid": "Logs",
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:DescribeLogStreams",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:GetLogEvents",
                ],
                "Resource": (
                    f"arn:aws:logs:{reg}:{acct}:log-group:/aws/bedrock-agentcore/runtimes/*"
                ),
            },
            {
                "Sid": "LogGroups",
                "Effect": "Allow",
                "Action": "logs:DescribeLogGroups",
                "Resource": f"arn:aws:logs:{reg}:{acct}:log-group:*",
            },
            {
                "Sid": "WorkloadIdentity",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:GetWorkloadAccessToken",
                    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                ],
                "Resource": [
                    f"{agentcore}:workload-identity-directory/default",
                    f"{agentcore}:workload-identity-directory/default/workload-identity/harness_*",
                ],
            },
            {
                "Sid": "CodeInterpreter",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:StartCodeInterpreterSession",
                    "bedrock-agentcore:StopCodeInterpreterSession",
                    "bedrock-agentcore:GetCodeInterpreterSession",
                    "bedrock-agentcore:ListCodeInterpreterSessions",
                    "bedrock-agentcore:InvokeCodeInterpreter",
                ],
                "Resource": f"arn:aws:bedrock-agentcore:{reg}:aws:code-interpreter/*",
            },
            {
                "Sid": "Memory",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:CreateEvent",
                    "bedrock-agentcore:DeleteEvent",
                    "bedrock-agentcore:GetEvent",
                    "bedrock-agentcore:ListEvents",
                    "bedrock-agentcore:RetrieveMemoryRecords",
                ],
                "Resource": f"{agentcore}:memory/*",
            },
            {
                "Sid": "ToolGateway",
                "Effect": "Allow",
                "Action": "bedrock-agentcore:InvokeGateway",
                "Resource": gateway_arn,
            },
        ]
        self.iam.put_role_policy(
            RoleName=ROLE,
            PolicyName="HarnessRuntime",
            PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}),
        )
        if created:
            time.sleep(10)  # IAM propagation
        put_param(self.ssm, _p("harness_role_arn"), f"arn:aws:iam::{acct}:role/{ROLE}")

    def delete_role(self) -> None:
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(RoleName=ROLE, PolicyName="HarnessRuntime")
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=ROLE)
        delete_param(self.ssm, _p("harness_role_arn"))

    # ---- memory -----------------------------------------------------------------------------

    def _memory(self) -> dict | None:
        for page in self.control.get_paginator("list_memories").paginate():
            for summary in page["memories"]:
                memory = self.control.get_memory(memoryId=summary["id"])["memory"]
                if memory.get("name") == MEMORY_NAME:
                    return memory
        return None

    def create_memory(self) -> None:
        memory = self._memory()
        if memory is None:
            memory = self.control.create_memory(
                name=MEMORY_NAME,
                description="Verity Customer memory: summaries, preferences and facts per actorId.",
                memoryExecutionRoleArn=get_param(self.ssm, _p("harness_role_arn")),
                eventExpiryDuration=MEMORY_EVENT_EXPIRY_DAYS,
                memoryStrategies=memory_strategies(),
            )["memory"]
        memory_id = memory["id"]

        def active() -> bool:
            status = self.control.get_memory(memoryId=memory_id)["memory"]["status"]
            if status == "FAILED":
                raise RuntimeError("memory entered FAILED")
            return status == "ACTIVE"

        wait_until(active, "AgentCore Memory", interval=5)
        put_param(self.ssm, _p("memory_id"), memory_id)
        put_param(self.ssm, _p("memory_arn"), memory["arn"])

    def delete_memory(self) -> None:
        memory = self._memory()
        if memory is not None:
            self.control.delete_memory(memoryId=memory["id"])
            wait_until(lambda: self._memory() is None, "memory to delete", interval=5)
        for name in ("memory_id", "memory_arn"):
            delete_param(self.ssm, _p(name))

    # ---- harness ----------------------------------------------------------------------------

    def _harness(self) -> dict | None:
        for page in self.control.get_paginator("list_harnesses").paginate():
            for h in page["harnesses"]:
                if h["harnessName"] == HARNESS_NAME:
                    return h
        return None

    def _system_prompt(self) -> str:
        bundle_id = get_param(self.ssm, bundle_id_param())
        if bundle_id is None:
            raise RuntimeError("no Config bundle in SSM: run provisioning.l7_config_bundle up")
        bundle = self.control.get_configuration_bundle(bundleId=bundle_id, branchName=BUNDLE_BRANCH)
        component = bundle["components"].get("harness")
        if component is None:
            raise RuntimeError("the Config bundle has no prompt for 'harness'")
        return component["configuration"]["systemPrompt"]

    def _environment(self) -> dict[str, str]:
        if not flag_enabled(self.ssm, "otlp_traces"):
            return {}
        key = self.secrets.get_secret_value(SecretId=DD_SECRET)["SecretString"]
        return otlp_environment(key, get_param(self.ssm, site_param(), DEFAULT_SITE))

    def create_harness(self) -> None:
        model_id = get_param(self.ssm, harness_model_param())
        gateway_arn = get_param(self.ssm, _p("harness_gateway_arn"))
        if model_id is None or gateway_arn is None:
            raise RuntimeError("run provisioning.l2_inference and l3_harness_gateway first")
        config = {
            "executionRoleArn": get_param(self.ssm, _p("harness_role_arn")),
            "model": {"bedrockModelConfig": {"modelId": model_id, "maxTokens": 4096}},
            "systemPrompt": [{"text": self._system_prompt()}],
            "tools": [
                {
                    "type": "agentcore_gateway",
                    "name": "registry-tools",
                    "config": {"agentCoreGateway": {"gatewayArn": gateway_arn}},
                },
                {
                    "type": "agentcore_code_interpreter",
                    "name": "code_interpreter",
                    "config": {"agentCoreCodeInterpreter": {}},
                },
            ],
            "allowedTools": ["*"],
            "memory": {
                "agentCoreMemoryConfiguration": {
                    "arn": get_param(self.ssm, _p("memory_arn")),
                    "messagesCount": 20,
                }
            },
            "maxIterations": 20,
            "maxTokens": 16384,
            "timeoutSeconds": 300,
            "environmentVariables": self._environment(),
        }
        existing = self._harness()
        if existing is None:
            harness_id = self.control.create_harness(harnessName=HARNESS_NAME, **config)["harness"][
                "harnessId"
            ]
        else:
            harness_id = existing["harnessId"]
            # update_harness wraps memory in an optional value; create_harness takes it bare
            update = {**config, "memory": {"optionalValue": config["memory"]}}
            self.control.update_harness(harnessId=harness_id, **update)

        def ready() -> bool:
            status = self.control.get_harness(harnessId=harness_id)["harness"]["status"]
            if "FAIL" in status:
                raise RuntimeError(f"harness entered {status}")
            return status == "READY"

        wait_until(ready, "the Harness", interval=10)
        arn = self.control.get_harness(harnessId=harness_id)["harness"]["arn"]
        put_param(self.ssm, _p("harness_id"), harness_id)
        put_param(self.ssm, _p("harness_arn"), arn)

    def delete_harness(self) -> None:
        harness = self._harness()
        if harness is not None:
            self.control.delete_harness(harnessId=harness["harnessId"])
            wait_until(lambda: self._harness() is None, "the Harness to delete", interval=10)
        for name in ("harness_id", "harness_arn"):
            delete_param(self.ssm, _p(name))

    def steps(self) -> list[Step]:
        return [
            Step("Harness role", self.create_role, self.delete_role),
            Step("Memory", self.create_memory, self.delete_memory),
            Step("Harness", self.create_harness, self.delete_harness),
        ]


def up(ssm=None) -> None:
    run_create(HarnessLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(HarnessLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_harness up|down")
    {"up": up, "down": down}[action]()
