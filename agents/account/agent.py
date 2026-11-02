"""Account agent: tells a Customer about their own plan, billing cycle and invoices."""

from a2a.types import AgentSkill
from strands import ToolContext, tool

from agents.specialist.gateway import GatewayClient
from agents.specialist.identity import call_as_customer
from agents.specialist.server import build_app, serve

AGENT = "account"
CHECK_ACCOUNT_TOOL = "account-tools___check_account_details"


def make_tools(gateway: GatewayClient) -> list:
    @tool(context=True)
    def check_account_details(tool_context: ToolContext) -> dict:
        """Look up the signed-in Customer's own plan, billing cycle, plan start date, price and
        invoices.

        Each invoice has a charge type (subscription, overage, setup or add-on).
        """
        return call_as_customer(gateway, CHECK_ACCOUNT_TOOL, tool_context)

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
    "Looks up the signed-in Customer's own plan, billing cycle and invoices. Only works "
    "for the Customer signed in to the Conversation."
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
