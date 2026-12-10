# 14: Retire the old pipeline and rewrite the README

**What to build:** The repo describes and contains only the AgentCore system.

**Blocked by:** 13

**Status:** ready-for-agent

- [ ] The LangGraph backend, its tests, the Chroma ingest and the old eval and stress scripts are deleted, along with dependencies used only by them
- [ ] The README explains the architecture (linking the architecture diagram and ADR 0004), how to provision and tear down each layer, the SSM flags, how to run the unit tests, and how to run experiments
- [ ] `.env.example` lists only what the new system needs
- [ ] All unit tests pass with no AWS credentials
