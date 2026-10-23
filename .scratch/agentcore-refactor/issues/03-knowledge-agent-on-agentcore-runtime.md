# 03: Knowledge agent on AgentCore Runtime

**What to build:** The Knowledge agent runs on AgentCore Runtime, answers CloudOps questions using `search_kb`, and can be discovered through the Agent registry. It sets the pattern every later specialist reuses.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] A reusable specialist template exists: Strands A2A server, model via LiteLLM to OpenAI with the model name in SSM and the key in Secrets Manager, prompt version read from the Config bundle at start-up, machine token fetched at start-up, Datadog sidecar for traces
- [ ] The Agent registry exists, and the Knowledge agent registers an agent card describing what it answers
- [ ] Invoking the agent directly with a CloudOps question returns an answer based on `search_kb` results, naming its source documents
- [ ] Per-call cost from LiteLLM is attached to the agent's model spans
- [ ] Provisioning and teardown cover the agent, its role, the registry and the Config bundle
