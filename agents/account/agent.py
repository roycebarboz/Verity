"""Account agent: tells a Customer about their own plan, billing cycle and invoices."""

from a2a.types import AgentSkill
from strands import tool

from agents.specialist.gateway import GatewayClient
from agents.specialist.server import build_app, serve

AGENT = "account"
CHECK_ACCOUNT_TOOL = "account-tools___check_account_details"


def make_tools(gateway: GatewayClient) -> list:
    @tool
    def check_account_details(identity: str) -> dict:
        """Look up the Customer's own plan, billing cycle, plan start date, price and invoices.

        Each invoice has a charge type (subscription, overage, setup or add-on).

        Args:
            identity: The identity assertion from the request, copied exactly and unchanged.
        """
        return gateway.call_tool(CHECK_ACCOUNT_TOOL, {"identity": identity})

    return [check_account_details]


SKILLS = [
    AgentSkill(
        id="customer-account",
        name="Customer account",
        description=(
            "Reads the signed-in Customer's own account: current plan, billing cycle (monthly "
            "or annual), plan start date, price, and invoices with their charge types."
        ),
        tags=["plan", "billing", "invoices"],
        examples=["What plan am I on?", "Show me my invoices."],
    )
]

DESCRIPTION = (
    "Looks up the signed-in Customer's own plan, billing cycle and invoices. Needs the identity "
    "assertion from the request, passed along unchanged."
)


def create_app():
    return build_app(
        agent=AGENT,
        display_name="Account Agent",
        description=DESCRIPTION,
        skills=SKILLS,
        make_tools=make_tools,
    )


if __name__ == "__main__":
    serve(create_app())
