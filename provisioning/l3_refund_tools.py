"""Layer 3: the Refund tool Lambda and its target on the Tool gateway.

    python -m provisioning.l3_refund_tools up|down

Needs l1_knowledge_base, l1_accounts and l3_tool_gateway. `check_eligible` verifies the identity
assertion and reads only the Customer named in it; `refund_policy` retrieves from the policy
documents in the Knowledge Base.
"""

import sys

from provisioning.common import run_create, run_teardown
from provisioning.customers import ACCOUNTS_TABLE
from provisioning.l3_data_tools import ToolsLayer, ToolsSpec

SCHEMA = [
    {
        "name": "refund_policy",
        "description": (
            "Search CloudOps' policy documents (refund, cancellation, acceptable use and the "
            "like) for what answers a question about refunds. Returns passages with the name "
            "of the source document each came from."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The policy question, in plain words",
                }
            },
            "required": ["question"],
        },
    },
    {
        "name": "check_eligible",
        "description": (
            "Check whether the signed-in Customer can get a refund under the refund policy. "
            "Returns eligible, a reason, the unused full months remaining, the annual price "
            "and, when eligible, the refund amount."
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
    },
]


def _statements(reg: str, acct: str) -> list:
    return [
        {
            "Effect": "Allow",
            "Action": "dynamodb:GetItem",
            "Resource": f"arn:aws:dynamodb:{reg}:{acct}:table/{ACCOUNTS_TABLE}",
        }
    ]


SPEC = ToolsSpec(
    key="refund",
    description="Refund policy lookup and the signed-in Customer's refund eligibility",
    schema=SCHEMA,
    statements=_statements,
    env={"ACCOUNTS_TABLE": ACCOUNTS_TABLE},
    kb=True,
)


def up(ssm=None) -> None:
    run_create(ToolsLayer(SPEC, ssm).steps())


def down(ssm=None) -> None:
    run_teardown(ToolsLayer(SPEC, ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_refund_tools up|down")
    {"up": up, "down": down}[action]()
