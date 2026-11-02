"""Layer 3: the Account tool Lambda and its target on the Tool gateway.

    python -m provisioning.l3_account_tools up|down

Needs l1_accounts and l3_tool_gateway. The Lambda verifies the identity assertion with the key
in Secrets Manager and reads only the Customer named in it.
"""

import sys

from provisioning.common import run_create, run_teardown
from provisioning.customers import ACCOUNTS_TABLE, INVOICES_TABLE
from provisioning.l3_data_tools import ToolsLayer, ToolsSpec

SCHEMA = [
    {
        "name": "check_account_details",
        "description": (
            "Get the signed-in Customer's own plan, billing cycle, plan start date, price, "
            "contact details and invoices (each with a charge type)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "identity": {
                    "type": "string",
                    "description": "The signed identity assertion, added by the agent's code",
                }
            },
            "required": ["identity"],
        },
    }
]


def _statements(reg: str, acct: str) -> list:
    return [
        {
            "Effect": "Allow",
            "Action": "dynamodb:GetItem",
            "Resource": f"arn:aws:dynamodb:{reg}:{acct}:table/{ACCOUNTS_TABLE}",
        },
        {
            "Effect": "Allow",
            "Action": "dynamodb:Query",
            "Resource": f"arn:aws:dynamodb:{reg}:{acct}:table/{INVOICES_TABLE}",
        },
    ]


SPEC = ToolsSpec(
    key="account",
    description="Read the signed-in Customer's own plan and invoices",
    schema=SCHEMA,
    statements=_statements,
    env={"ACCOUNTS_TABLE": ACCOUNTS_TABLE, "INVOICES_TABLE": INVOICES_TABLE},
)


def up(ssm=None) -> None:
    run_create(ToolsLayer(SPEC, ssm).steps())


def down(ssm=None) -> None:
    run_teardown(ToolsLayer(SPEC, ssm).steps())


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l3_account_tools up|down")
    {"up": up, "down": down}[action]()
