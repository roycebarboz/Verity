"""Refund agent: answers refund policy questions and checks whether a Customer is eligible."""

from a2a.types import AgentSkill
from strands import tool

from agents.specialist.gateway import GatewayClient
from agents.specialist.server import build_app, serve

AGENT = "refund"
REFUND_POLICY_TOOL = "refund-tools___refund_policy"
CHECK_ELIGIBLE_TOOL = "refund-tools___check_eligible"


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

    return [refund_policy, check_eligible]


SKILLS = [
    AgentSkill(
        id="refund-eligibility",
        name="Refund eligibility",
        description=(
            "Answers refund policy questions and checks whether the signed-in Customer is "
            "eligible for a refund: monthly plans never, annual plans within 12 months for "
            "unused full months, overage, setup and add-on charges excluded."
        ),
        tags=["refund", "eligibility", "policy"],
        examples=["Can I get a refund?", "What is the refund policy for annual plans?"],
    )
]

DESCRIPTION = (
    "Answers refund policy questions and checks whether the signed-in Customer is eligible for a "
    "refund, with the reason, the months remaining and the annual price. Needs the identity "
    "assertion from the request, passed along unchanged."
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
