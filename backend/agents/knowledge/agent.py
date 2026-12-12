"""Knowledge agent: answers CloudOps questions from the knowledge base, naming its sources."""

from a2a.types import AgentSkill
from strands import tool

from agents.specialist.gateway import GatewayClient
from agents.specialist.server import build_app, serve

AGENT = "knowledge"
SEARCH_KB_TOOL = "kb-tools___search_kb"


def make_tools(gateway: GatewayClient) -> list:
    @tool
    def search_kb(query: str) -> dict:
        """Search the CloudOps knowledge base.

        Returns the most relevant passages, each with the name of the source document it came
        from. Call it again with a different query if the first results don't answer the question.

        Args:
            query: What to look up, in plain words.
        """
        return gateway.call_tool(SEARCH_KB_TOOL, {"query": query})

    return [search_kb]


SKILLS = [
    AgentSkill(
        id="cloudops-knowledge",
        name="CloudOps knowledge",
        description=(
            "Answers CloudOps questions from the knowledge base: how-to (API keys, MFA, SSO, "
            "CLI, backups), troubleshooting and error codes, pricing, plans, tax and invoices, "
            "and policies (SLA, data retention, acceptable use, privacy). Cites source documents."
        ),
        tags=["how-to", "troubleshooting", "pricing", "policy"],
        examples=["How do I rotate an API key?", "What is the data retention policy?"],
    )
]

DESCRIPTION = (
    "Answers questions about CloudOps products, errors, pricing and policies from the CloudOps "
    "knowledge base, and names the documents the answer came from."
)


def create_app():
    return build_app(
        agent=AGENT,
        display_name="Knowledge Agent",
        description=DESCRIPTION,
        skills=SKILLS,
        make_tools=make_tools,
        grounding_tools=frozenset({"search_kb"}),
    )


if __name__ == "__main__":
    serve(create_app())
