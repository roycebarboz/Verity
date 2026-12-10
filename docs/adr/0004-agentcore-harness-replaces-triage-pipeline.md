# An AgentCore Harness replaces the fixed triage pipeline

Verity becomes a conversational assistant built to the AgentCore reference architecture in `pluggable-agentic-ai-framework/`: an AgentCore Harness, the orchestrator, discovers specialist A2A agents through the AgentCore Registry, and those agents call Lambda tools through a JWT-authenticated Tool Gateway. The five-agent LangGraph pipeline (Bouncer, Librarian, Drafter, Verifier, Dispatcher) and the local-only mode retire. We chose this to demonstrate the full layered architecture end to end, accepting that the Harness, an LLM, decides the routing.

## Consequences

- The pipeline's hard guarantees are gone: no fixed "verify before send" step and no capped redraft loop. Their protections move to L4 and L6: a Bedrock Guardrail for prompt attacks and PII masking, AI Guard as an LLM judge on agents and the Tool Gateway, and Datadog Evaluations after the fact. Do not reintroduce a deterministic pipeline inside an agent to win them back. That option was considered and rejected.
- The Harness can only use Bedrock models, so it is an explicit exception to ADR 0002. Specialist agents still call models through LiteLLM.
- Nothing runs without AWS. Evaluation runs against the deployed system.
- Unit of work changes from a ticket with one outcome to a Conversation that may end in Escalation.
