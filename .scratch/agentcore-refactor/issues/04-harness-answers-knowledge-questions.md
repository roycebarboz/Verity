# 04: Harness answers knowledge questions

**What to build:** Invoking the Harness with a CloudOps question makes it search the registry, delegate to the Knowledge agent, and return a grounded answer. It also remembers the Customer across sessions.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] The IAM-authenticated Harness gateway and the Registry Lambda (search and invoke) exist
- [ ] AgentCore Memory exists with short-term history and long-term summaries, preferences and facts, scoped per actorId
- [ ] The Harness runs on a Bedrock model whose ID is in SSM, with system prompt v1 from the Config bundle, plus Memory, the Code interpreter and the registry tools
- [ ] The Harness prompt acknowledges stated preferences without starting a workflow, and tells the Harness never to invent memories
- [ ] OTLP trace export to Datadog is configured and switched by its SSM flag; with the flag off the Harness still works
- [ ] A script invokes the Harness with an actorId and session and gets a streamed, grounded answer to a KB question
