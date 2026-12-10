# 03: Knowledge agent on AgentCore Runtime

**What to build:** The Knowledge agent runs on AgentCore Runtime, answers CloudOps questions using `search_kb`, and can be discovered through the Agent registry. It sets the pattern every later specialist reuses.

**Blocked by:** 02

**Status:** resolved

- [x] A reusable specialist template exists: Strands A2A server, model via LiteLLM to OpenAI with the model name in SSM and the key in Secrets Manager, prompt version read from the Config bundle at start-up, machine token fetched at start-up, Datadog sidecar for traces
- [x] The Agent registry exists, and the Knowledge agent registers an agent card describing what it answers
- [x] Invoking the agent directly with a CloudOps question returns an answer based on `search_kb` results, naming its source documents
- [x] Per-call cost from LiteLLM is attached to the agent's model spans
- [x] Provisioning and teardown cover the agent, its role, the registry and the Config bundle
- [ ] The sidecar is proven end to end: `python -m provisioning.smoke_datadog` finds the agent's APM span, LLM Observability agent span and invocation metric in Datadog (an agent answers normally with a dead sidecar, so answering is not proof)
