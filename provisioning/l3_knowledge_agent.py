"""Layer 3: the Knowledge agent on AgentCore Runtime, registered in the Agent registry.

    python -m provisioning.l3_knowledge_agent up|down

Needs, in order: l1_knowledge_base, l3_tool_gateway, l2_inference, l6_datadog, l7_config_bundle
and l3_registry. Tear this down before l3_registry.
"""

import sys

from provisioning.common import run_create, run_teardown
from provisioning.l3_specialist import (
    Specialist,
    SpecialistLayer,
    runtime_url,
    signed_request,
)

__all__ = ["runtime_url", "signed_request"]  # the smoke script reuses them

SPEC = Specialist("knowledge")


def up(ssm=None) -> None:
    run_create(SpecialistLayer(SPEC, ssm).steps())


def down(ssm=None) -> None:
    run_teardown(SpecialistLayer(SPEC, ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_knowledge_agent up|down")
    {"up": up, "down": down}[action]()
