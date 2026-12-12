"""Layer 7: the Config bundle that carries each agent's prompt.

    python -m provisioning.l7_config_bundle up|down

Prompts are versioned files in `prompts/` (`<agent>_<version>.md`); `prompts/active.json` says
which version each agent runs. Agents read their prompt from the bundle at start-up. Re-running
adds a bundle version only when a prompt or the active version actually changed. Promoting a
prompt is a manual edit of `active.json` followed by a re-run.
"""

import json
import sys
from pathlib import Path

import boto3

from agents.specialist.config import BUNDLE_BRANCH as BRANCH
from agents.specialist.config import bundle_id_param
from provisioning.common import (
    Step,
    delete_param,
    put_param,
    region,
    run_create,
    run_teardown,
    ssm_client,
)

BUNDLE_NAME = "verity_prompts"
PROMPTS_DIR = Path(__file__).resolve().parent.parent.parent / "prompts"


def build_components(prompts_dir: Path = PROMPTS_DIR) -> dict:
    active = json.loads((prompts_dir / "active.json").read_text())
    return {
        agent: {
            "configuration": {
                "systemPrompt": (prompts_dir / f"{agent}_{version}.md").read_text().strip(),
                "promptVersion": version,
            }
        }
        for agent, version in active.items()
    }


class ConfigBundleLayer:
    def __init__(self, ssm=None, control=None):
        self.ssm = ssm or ssm_client()
        self.control = control or boto3.client("bedrock-agentcore-control", region_name=region())

    def _find(self) -> str | None:
        for page in self.control.get_paginator("list_configuration_bundles").paginate():
            for bundle in page.get("bundles", []):
                if bundle["bundleName"] == BUNDLE_NAME:
                    return bundle["bundleId"]
        return None

    def publish(self) -> None:
        components = build_components()
        bundle_id = self._find()
        if bundle_id is None:
            bundle_id = self.control.create_configuration_bundle(
                bundleName=BUNDLE_NAME,
                description="Verity agent prompts, one component per agent.",
                components=components,
                branchName=BRANCH,
                commitMessage="Publish prompts",
            )["bundleId"]
        else:
            current = self.control.get_configuration_bundle(bundleId=bundle_id, branchName=BRANCH)
            if current["components"] != components:
                self.control.update_configuration_bundle(
                    bundleId=bundle_id,
                    components=components,
                    parentVersionIds=[current["versionId"]],
                    branchName=BRANCH,
                    commitMessage="Publish prompts",
                )
        put_param(self.ssm, bundle_id_param(), bundle_id)

    def delete(self) -> None:
        bundle_id = self._find()
        if bundle_id is not None:
            self.control.delete_configuration_bundle(bundleId=bundle_id)
        delete_param(self.ssm, bundle_id_param())

    def steps(self) -> list[Step]:
        return [Step("prompt bundle", self.publish, self.delete)]


def up(ssm=None) -> None:
    run_create(ConfigBundleLayer(ssm).steps())


def down(ssm=None) -> None:
    run_teardown(ConfigBundleLayer(ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l7_config_bundle up|down")
    {"up": up, "down": down}[action]()
