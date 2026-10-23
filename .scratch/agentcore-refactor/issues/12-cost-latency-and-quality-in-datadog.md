# 12: Cost, latency and quality in Datadog

**What to build:** An operator can see what Conversations cost per agent, how fast they are, and how well-grounded the replies are, and gets alerted on regressions.

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] Per-agent cost (from LiteLLM) and latency are submitted as custom metrics
- [ ] Monitors exist for latency and error rate, plus a 99% SLO over 7 days
- [ ] A grounding judge scores whether each reply is supported by the knowledge-base content it used; Datadog managed evaluations are enabled
- [ ] AI Guard blocks are recorded as blocked, not as quality failures
- [ ] Everything is created by provisioning scripts with teardown and works with the optional flags off
