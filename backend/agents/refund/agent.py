"""Refund agent: answers policy questions, checks eligibility, records confirmed Refunds."""

from a2a.types import AgentSkill
from strands import ToolContext, tool

from agents.specialist.gateway import GatewayClient
from agents.specialist.identity import call_as_customer
from agents.specialist.server import build_app, serve

AGENT = "refund"
REFUND_POLICY_TOOL = "refund-tools___refund_policy"
CHECK_ELIGIBLE_TOOL = "refund-tools___check_eligible"
PROCESS_REFUND_TOOL = "refund-tools___process_refund"


def make_tools(gateway: GatewayClient) -> list:
    @tool
    def refund_policy(question: str) -> dict:
        """Search CloudOps' policy documents for the answer to a refund policy question.

        Returns the most relevant passages, each with the name of the source document it came
        from.

        Args:
            question: The policy question, in plain words.
        """
        return gateway.call_tool(REFUND_POLICY_TOOL, {"question": question})

    @tool(context=True)
    def check_eligible(tool_context: ToolContext) -> dict:
        """Check whether the signed-in Customer can get a refund under the refund policy.

        Returns whether they are eligible, the reason, the unused full months remaining, the
        annual price and, when eligible, the refund amount.
        """
        return call_as_customer(gateway, CHECK_ELIGIBLE_TOOL, tool_context)

    @tool(context=True)
    def process_refund(months: int, amount: str, reason: str, tool_context: ToolContext) -> dict:
        """Record a refund for the Customer. Only call this after they have explicitly confirmed.

        The tool re-checks eligibility and refuses unless months and amount are exactly what
        check_eligible returned. Returns the refund ID, the amount and when it will arrive.

        Args:
            months: The unused full months, exactly as check_eligible returned them.
            amount: The refund amount, exactly as check_eligible returned it.
            reason: Why the refund is being made, in a short sentence.
        """
        return call_as_customer(
            gateway,
            PROCESS_REFUND_TOOL,
            tool_context,
            {"months": months, "amount": amount, "reason": reason},
        )

    return [refund_policy, check_eligible, process_refund]


SKILLS = [
    AgentSkill(
        id="refund-eligibility",
        name="Refund eligibility",
        description=(
            "Answers refund policy questions and checks whether the signed-in Customer is "
            "eligible for a refund: monthly plans never, annual plans within 12 months for "
            "unused full months, overage, setup and add-on charges excluded. Records the "
            "refund once the Customer has explicitly confirmed it."
        ),
        tags=["refund", "eligibility", "policy"],
        examples=["Can I get a refund?", "What is the refund policy for annual plans?"],
    )
]

DESCRIPTION = (
    "Answers refund policy questions and checks whether the signed-in Customer is eligible for a "
    "refund, with the reason, the months remaining and the annual price, and records the refund "
    "when the Customer has explicitly confirmed it (pass the confirmation in the message). "
    "Only works for the Customer signed in to the Conversation."
)


def create_app():
    return build_app(
        agent=AGENT,
        display_name="Refund Agent",
        description=DESCRIPTION,
        skills=SKILLS,
        make_tools=make_tools,
        grounding_tools=frozenset({"refund_policy"}),
    )


if __name__ == "__main__":
    serve(create_app())
