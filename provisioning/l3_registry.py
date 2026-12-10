"""Layer 3: the Agent registry the Harness searches for specialists.

    python -m provisioning.l3_registry up|down

Specialists add their own agent card as a record (see l3_knowledge_agent). Records are
auto-approved. Tear specialists down first: a registry with records can't be deleted.
"""

import sys

import boto3

from provisioning.common import (
    Step,
    delete_param,
    param_name,
    put_param,
    region,
    run_create,
    run_teardown,
    ssm_client,
    wait_until,
)

REGISTRY_NAME = "verity_agent_registry"


def registry_id_param() -> str:
    return param_name("l3", "registry_id")


class RegistryLayer:
    def __init__(self, ssm=None, registry=None):
        self.ssm = ssm or ssm_client()
        self.registry = registry or boto3.client("agent-registry-control", region_name=region())

    def find(self) -> str | None:
        for page in self.registry.get_paginator("list_registries").paginate():
            for reg in page["registries"]:
                if reg["name"] == REGISTRY_NAME:
                    return reg["registryArn"].rsplit("/", 1)[-1]
        return None

    def create(self) -> None:
        registry_id = self.find()
        if registry_id is None:
            arn = self.registry.create_registry(
                name=REGISTRY_NAME,
                description="Verity specialist agents, discoverable by the Harness.",
                approvalConfiguration={"autoApprovalRules": ["APPROVE_ALL"]},
            )["registryArn"]
            registry_id = arn.rsplit("/", 1)[-1]

        def ready() -> bool:
            status = self.registry.get_registry(registryId=registry_id)["status"]
            if status.endswith("FAILED"):
                raise RuntimeError(f"registry entered {status}")
            return status == "READY"

        wait_until(ready, "the registry", interval=5)
        put_param(self.ssm, registry_id_param(), registry_id)

    def delete(self) -> None:
        registry_id = self.find()
        if registry_id is not None:
            self.registry.delete_registry(registryId=registry_id)
            wait_until(lambda: self.find() is None, "the registry to delete", interval=5)
        delete_param(self.ssm, registry_id_param())

    def steps(self) -> list[Step]:
        return [Step("registry", self.create, self.delete)]


def up(ssm=None) -> None:
    run_create(RegistryLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(RegistryLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_registry up|down")
    {"up": up, "down": down}[action]()
