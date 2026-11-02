"""Refund agent: answers policy questions, checks eligibility, records confirmed Refunds."""

from a2a.types import AgentSkill
from strands import tool

from agents.specialist.gateway import GatewayClient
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

    @tool
    def check_eligible(identity: str) -> dict:
        """Check whether the Customer can get a refund under the refund policy.

        Returns whether they are eligible, the reason, the unused full months remaining, the
        annual price and, when eligible, the refund amount.

        Args:
            identity: The identity assertion from the request, copied exactly and unchanged.
        """
        return gateway.call_tool(CHECK_ELIGIBLE_TOOL, {"identity": identity})

    @tool
    def process_refund(identity: str, months: int, amount: str, reason: str) -> dict:
        """Record a refund for the Customer. Only call this after they have explicitly confirmed.

        The tool re-checks eligibility and refuses unless months and amount are exactly what
        check_eligible returned. Returns the refund ID, the amount and when it will arrive.

        Args:
            identity: The identity assertion from the request, copied exactly and unchanged.
            months: The unused full months, exactly as check_eligible returned them.
            amount: The refund amount, exactly as check_eligible returned it.
            reason: Why the refund is being made, in a short sentence.
        """
        return gateway.call_tool(
            PROCESS_REFUND_TOOL,
            {"identity": identity, "months": months, "amount": amount, "reason": reason},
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
    "Needs the identity assertion from the request, passed along unchanged."
)


def create_app():
    return build_app(
        agent=AGENT,
        display_name="Refund Agent",
        description=DESCRIPTION,
        skills=SKILLS,
        make_tools=make_tools,
    )


if __name__ == "__main__":
    serve(create_app())
