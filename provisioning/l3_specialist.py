"""Layer 3: a specialist agent on AgentCore Runtime, registered in the Agent registry.

The shared provisioning for every specialist; each one has a thin script that names it (see
l3_knowledge_agent). The image is built by AgentCore's CodeBuild from a clean directory holding
only `agents/` and the sidecar Dockerfile. Tear specialists down before l3_registry.
"""

import json
import os
import shutil
import sys
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import boto3
import requests
from agents.specialist.config import OPENAI_SECRET
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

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
from provisioning.l3_registry import registry_id_param
from provisioning.l6_datadog import DD_SECRET, site_param

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Specialist:
    key: str  # "knowledge": the package under agents/ and the prefix of its SSM parameters

    @property
    def name(self) -> str:
        return f"verity_{self.key}_agent"

    @property
    def module(self) -> str:
        return f"agents.{self.key}.agent"

    @property
    def role(self) -> str:
        return f"verity-{self.key}-agent-role"

    @property
    def record(self) -> str:
        return f"verity_{self.key}_agent_record"

    @property
    def ecr_repo(self) -> str:
        return f"bedrock-agentcore-{self.name}"

    @property
    def codebuild_project(self) -> str:
        return f"bedrock-agentcore-{self.name}-builder"


def _p(name: str) -> str:
    return param_name("l3", name)


def runtime_url(arn: str, reg: str) -> str:
    host = f"https://bedrock-agentcore.{reg}.amazonaws.com"
    return f"{host}/runtimes/{quote(arn, safe='')}/invocations"


def signed_request(
    method: str, url: str, reg: str, body: str | None = None
) -> requests.Response:
    """Call a Runtime endpoint with the caller's AWS credentials (SigV4)."""
    headers = {"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": str(uuid.uuid4())}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = AWSRequest(method=method, url=url, data=body, headers=headers)
    creds = boto3.Session(region_name=reg).get_credentials().get_frozen_credentials()
    SigV4Auth(creds, "bedrock-agentcore", reg).add_auth(req)
    return requests.request(
        method, url, data=body, headers=dict(req.headers), timeout=120
    )


@contextmanager
def build_dir():
    """A clean directory with only what the image needs, as the working directory."""
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(
            ROOT / "agents",
            Path(tmp) / "agents",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        shutil.copyfile(
            ROOT / "agents" / "sidecar" / "Dockerfile", Path(tmp) / "Dockerfile"
        )
        cwd = os.getcwd()
        os.chdir(tmp)
        try:
            yield tmp
        finally:
            os.chdir(cwd)


class SpecialistLayer:
    def __init__(self, spec: Specialist, ssm=None):
        self.spec = spec
        self.region = region()
        self.ssm = ssm or ssm_client()
        self.iam = boto3.client("iam", region_name=self.region)
        self.control = boto3.client(
            "bedrock-agentcore-control", region_name=self.region
        )
        self.registry = boto3.client("agent-registry-control", region_name=self.region)
        self.account = boto3.client(
            "sts", region_name=self.region
        ).get_caller_identity()["Account"]

    # ---- role -------------------------------------------------------------------------------

    def create_role(self) -> None:
        trust = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                    "Action": "sts:AssumeRole",
                }
            ],
        }
        with ignore_client_error("EntityAlreadyExists"):
            self.iam.create_role(
                RoleName=self.spec.role, AssumeRolePolicyDocument=json.dumps(trust)
            )
        acct, reg = self.account, self.region
        secret_arns = [
            f"arn:aws:secretsmanager:{reg}:{acct}:secret:{name}-*"
            for name in (OPENAI_SECRET, DD_SECRET)
        ]
        pool_id = get_param(self.ssm, _p("user_pool_id"))
        statements = [
            {
                "Sid": "ImagePull",
                "Effect": "Allow",
                "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
                "Resource": f"arn:aws:ecr:{reg}:{acct}:repository/{self.spec.ecr_repo}",
            },
            {
                "Sid": "EcrAuth",
                "Effect": "Allow",
                "Action": "ecr:GetAuthorizationToken",
                "Resource": "*",
            },
            {
                "Sid": "Logs",
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                "Resource": (
                    f"arn:aws:logs:{reg}:{acct}:log-group:/aws/bedrock-agentcore/runtimes/*"
                ),
            },
            {
                "Sid": "WorkloadIdentity",
                "Effect": "Allow",
                "Action": [
                    "bedrock-agentcore:GetWorkloadAccessToken",
                    "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
                ],
                "Resource": [
                    f"arn:aws:bedrock-agentcore:{reg}:{acct}:workload-identity-directory/default",
                    f"arn:aws:bedrock-agentcore:{reg}:{acct}:workload-identity-directory/default/workload-identity/*",
                ],
            },
            {
                "Sid": "StartupConfig",
                "Effect": "Allow",
                "Action": "ssm:GetParameter",
                "Resource": f"arn:aws:ssm:{reg}:{acct}:parameter/verity/*",
            },
            {
                "Sid": "Secrets",
                "Effect": "Allow",
                "Action": "secretsmanager:GetSecretValue",
                "Resource": secret_arns,
            },
            {
                "Sid": "MachineClientSecret",
                "Effect": "Allow",
                "Action": "cognito-idp:DescribeUserPoolClient",
                "Resource": f"arn:aws:cognito-idp:{reg}:{acct}:userpool/{pool_id}",
            },
            {
                "Sid": "PromptBundle",
                "Effect": "Allow",
                "Action": "bedrock-agentcore:GetConfigurationBundle",
                "Resource": "*",
            },
        ]
        self.iam.put_role_policy(
            RoleName=self.spec.role,
            PolicyName="AgentRuntime",
            PolicyDocument=json.dumps(
                {"Version": "2012-10-17", "Statement": statements}
            ),
        )
        put_param(
            self.ssm,
            _p(f"{self.spec.key}_role_arn"),
            self.iam.get_role(RoleName=self.spec.role)["Role"]["Arn"],
        )

    def delete_role(self) -> None:
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role_policy(
                RoleName=self.spec.role, PolicyName="AgentRuntime"
            )
        with ignore_client_error("NoSuchEntity"):
            self.iam.delete_role(RoleName=self.spec.role)
        delete_param(self.ssm, _p(f"{self.spec.key}_role_arn"))

    # ---- runtime ----------------------------------------------------------------------------

    def _runtime(self) -> dict | None:
        for page in self.control.get_paginator("list_agent_runtimes").paginate():
            for rt in page["agentRuntimes"]:
                if rt["agentRuntimeName"] == self.spec.name:
                    return rt
        return None

    def create_runtime(self) -> None:
        from bedrock_agentcore_starter_toolkit import Runtime

        role_arn = get_param(self.ssm, _p(f"{self.spec.key}_role_arn"))
        env = {
            "AGENT_MODULE": self.spec.module,
            "DD_API_KEY_SECRET": DD_SECRET,
            "DD_SITE": get_param(self.ssm, site_param(), "us5.datadoghq.com"),
            "DD_SERVICE": f"verity-{self.spec.key}-agent",
            "DD_ENV": "dev",
            "LLMOBS_ENABLED": "true",
            "DD_LLMOBS_ML_APP": "verity",
        }
        with build_dir():
            toolkit = Runtime()
            toolkit.configure(
                entrypoint=f"agents/{self.spec.key}/agent.py",
                execution_role=role_arn,
                auto_create_ecr=True,
                requirements_file="agents/requirements.txt",
                region=self.region,
                agent_name=self.spec.name,
                protocol="A2A",
                disable_otel=True,  # ADOT off: the Datadog sidecar owns telemetry
            )
            launched = toolkit.launch(auto_update_on_conflict=True, env_vars=env)
        arn = launched.agent_arn
        runtime_id = arn.rsplit("/", 1)[-1]

        def ready() -> bool:
            status = self.control.get_agent_runtime(agentRuntimeId=runtime_id)["status"]
            if status.endswith("FAILED"):
                raise RuntimeError(f"runtime entered {status}")
            return status == "READY"

        wait_until(ready, "the runtime", interval=10)
        put_param(self.ssm, _p(f"{self.spec.key}_runtime_arn"), arn)
        put_param(self.ssm, _p(f"{self.spec.key}_runtime_id"), runtime_id)

    def delete_runtime(self) -> None:
        runtime = self._runtime()
        if runtime is not None:
            self.control.delete_agent_runtime(agentRuntimeId=runtime["agentRuntimeId"])
            wait_until(
                lambda: self._runtime() is None, "the runtime to delete", interval=10
            )
            logs = boto3.client("logs", region_name=self.region)
            with ignore_client_error("ResourceNotFoundException"):
                logs.delete_log_group(
                    logGroupName=f"/aws/bedrock-agentcore/runtimes/{runtime['agentRuntimeId']}-DEFAULT"
                )
        with ignore_client_error("RepositoryNotFoundException"):
            boto3.client("ecr", region_name=self.region).delete_repository(
                repositoryName=self.spec.ecr_repo, force=True
            )
        with ignore_client_error("ResourceNotFoundException"):
            boto3.client("codebuild", region_name=self.region).delete_project(
                name=self.spec.codebuild_project
            )
        for name in ("runtime_arn", "runtime_id"):
            delete_param(self.ssm, _p(f"{self.spec.key}_{name}"))

    # ---- registry record --------------------------------------------------------------------

    def _record_id(self, registry_id: str) -> str | None:
        for page in self.registry.get_paginator("list_registry_records").paginate(
            registryId=registry_id
        ):
            for rec in page["registryRecords"]:
                if rec["name"] == self.spec.record:
                    return rec["recordId"]
        return None

    def register(self) -> None:
        registry_id = get_param(self.ssm, registry_id_param())
        if registry_id is None:
            sys.exit("run provisioning.l3_registry first")
        arn = get_param(self.ssm, _p(f"{self.spec.key}_runtime_arn"))
        url = runtime_url(arn, self.region)

        resp = signed_request("GET", f"{url}/.well-known/agent-card.json", self.region)
        resp.raise_for_status()
        card = resp.json()
        card["url"] = url  # where the Harness should call this agent

        existing = self._record_id(registry_id)
        if (
            existing is not None
        ):  # re-register so the card always matches the deployed agent
            self._delete_record(registry_id, existing)
        arn_out = self.registry.create_registry_record(
            registryId=registry_id,
            name=self.spec.record,
            displayName=card["name"],
            description=card["description"],
            recordType="AGENT",
            recordVersion="1.0",
            descriptors={"a2aAgentCard": {"data": json.dumps(card)}},
        )["recordArn"]
        record_id = arn_out.rsplit("/", 1)[-1]

        def settled() -> bool:
            status = self.registry.get_registry_record(
                registryId=registry_id, recordId=record_id
            )["status"]
            if status.endswith("FAILED"):
                raise RuntimeError(f"registry record entered {status}")
            return status not in ("CREATING", "UPDATING")

        wait_until(settled, "the registry record", interval=2)
        status = self.registry.get_registry_record(
            registryId=registry_id, recordId=record_id
        )["status"]
        if status != "APPROVED":
            self.registry.submit_registry_record_for_approval(
                registryId=registry_id, recordId=record_id
            )
        put_param(self.ssm, _p(f"{self.spec.key}_record_id"), record_id)

    def _delete_record(self, registry_id: str, record_id: str) -> None:
        with ignore_client_error("ResourceNotFoundException"):
            self.registry.delete_registry_record(
                registryId=registry_id, recordId=record_id
            )

        def gone() -> bool:
            return self._record_id(registry_id) is None

        wait_until(gone, "the registry record to delete", interval=2)

    def unregister(self) -> None:
        registry_id = get_param(self.ssm, registry_id_param())
        if registry_id is not None:
            try:
                record_id = self._record_id(registry_id)
            except self.registry.exceptions.ResourceNotFoundException:
                record_id = None
            if record_id is not None:
                self._delete_record(registry_id, record_id)
        delete_param(self.ssm, _p(f"{self.spec.key}_record_id"))

    def steps(self) -> list[Step]:
        return [
            Step("agent role", self.create_role, self.delete_role),
            Step("agent runtime", self.create_runtime, self.delete_runtime),
            Step("registry record", self.register, self.unregister),
        ]
