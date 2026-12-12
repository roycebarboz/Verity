"""Escalation agent: chooses a route from the escalation guides and hands the Conversation to a human."""

from a2a.types import AgentSkill
from strands import ToolContext, tool

from agents.specialist.gateway import GatewayClient
from agents.specialist.identity import call_as_customer
from agents.specialist.server import build_app, serve

AGENT = "escalation"
GUIDES_TOOL = "escalation-tools___escalation_guides"
OPEN_ESCALATION_TOOL = "escalation-tools___open_escalation"


def make_tools(gateway: GatewayClient) -> list:
    @tool
    def escalation_guides(situation: str) -> dict:
        """Search CloudOps' escalation guides for which route fits a Customer's situation.

        Returns the most relevant passages, each with the name of the guide it came from.

        Args:
            situation: The Customer's problem, in plain words.
        """
        return gateway.call_tool(GUIDES_TOOL, {"question": situation})

    @tool(context=True)
    def open_escalation(route: str, summary: str, tool_context: ToolContext) -> dict:
        """Hand the Conversation to a human and close it.

        Args:
            route: One of tier2, engineering, legal_compliance, outage_communication, vip.
            summary: What the Customer needs and what has been tried, for the human who follows up.
        """
        return call_as_customer(
            gateway, OPEN_ESCALATION_TOOL, tool_context, {"route": route, "summary": summary}
        )

    return [escalation_guides, open_escalation]


SKILLS = [
    AgentSkill(
        id="escalation",
        name="Escalation",
        description=(
            "Chooses the right human route for a Customer (Tier 2, engineering, legal and "
            "compliance, outage communication or VIP) from CloudOps' escalation guides, opens "
            "an Escalation and closes the Conversation."
        ),
        tags=["escalation", "human", "outage", "legal"],
        examples=["I want to talk to a person", "Our production cluster has been down for hours"],
    )
]

DESCRIPTION = (
    "Hands the Conversation to a human: use when the Customer asks for a person, or their "
    "problem matches CloudOps escalation rules (an outage, an engineering defect, a legal or "
    "compliance matter, a VIP account, or something Tier 2 must handle). Opens an Escalation "
    "and closes the Conversation. Only works for the Customer signed in to the Conversation."
)


def create_app():
    return build_app(
        agent=AGENT,
        display_name="Escalation Agent",
        description=DESCRIPTION,
        skills=SKILLS,
        make_tools=make_tools,
    )


if __name__ == "__main__":
    serve(create_app())
