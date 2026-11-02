"""Layer 3: the Escalation tool Lambda and its target on the Tool gateway.

    python -m provisioning.l3_escalation_tools up|down

Needs l1_knowledge_base, l1_accounts and l3_tool_gateway. `escalation_guides` retrieves from the
escalation guides in the Knowledge Base; `open_escalation` verifies the identity assertion,
records an Escalation for the Customer and Conversation it names, and marks the Conversation
closed.
"""

import sys

from provisioning.common import run_create, run_teardown
from provisioning.customers import CONVERSATIONS_TABLE, ESCALATIONS_TABLE
from provisioning.l3_data_tools import ToolsLayer, ToolsSpec

ROUTES = ["tier2", "engineering", "legal_compliance", "outage_communication", "vip"]

SCHEMA = [
    {
        "name": "escalation_guides",
        "description": (
            "Search CloudOps' escalation guides (Tier 2, engineering, legal and compliance, "
            "outage communication, VIP handling) for which route fits a Customer's situation. "
            "Returns passages with the name of the guide each came from."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The Customer's situation, in plain words",
                }
            },
            "required": ["question"],
        },
    },
    {
        "name": "open_escalation",
        "description": (
            "Hand the signed-in Customer's Conversation to a human: records an Escalation and "
            "closes the Conversation. Returns the escalation ID."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "identity": {
                    "type": "string",
                    "description": "The signed identity assertion, added by the agent's code",
                },
                "route": {
                    "type": "string",
                    "description": f"Who takes it over: one of {', '.join(ROUTES)}",
                },
                "summary": {
                    "type": "string",
                    "description": "What the Customer needs, for the human who follows up",
                },
            },
            "required": ["identity", "route", "summary"],
        },
    },
]


def _statements(reg: str, acct: str) -> list:
    return [
        {
            "Effect": "Allow",
            "Action": ["dynamodb:PutItem"],
            "Resource": [
                f"arn:aws:dynamodb:{reg}:{acct}:table/{ESCALATIONS_TABLE}",
                f"arn:aws:dynamodb:{reg}:{acct}:table/{CONVERSATIONS_TABLE}",
            ],
        }
    ]


SPEC = ToolsSpec(
    key="escalation",
    description="Escalation guide lookup and opening an Escalation that closes the Conversation",
    schema=SCHEMA,
    statements=_statements,
    env={"ESCALATIONS_TABLE": ESCALATIONS_TABLE, "CONVERSATIONS_TABLE": CONVERSATIONS_TABLE},
    kb=True,
)


def up(ssm=None) -> None:
    run_create(ToolsLayer(SPEC, ssm).steps())


def down(ssm=None) -> None:
    run_teardown(ToolsLayer(SPEC, ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_escalation_tools up|down")
    {"up": up, "down": down}[action]()
