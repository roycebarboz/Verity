# 12: Cost, latency and quality in Datadog

**What to build:** An operator can see what Conversations cost per agent, how fast they are, and how well-grounded the replies are, and gets alerted on regressions.

**Blocked by:** 04

**Status:** ready-for-agent

- [x] Per-agent cost (from LiteLLM) and latency are submitted as custom metrics
- [x] Monitors exist for latency and error rate, plus a 99% SLO over 7 days
- [x] A grounding judge scores whether each reply is supported by the knowledge-base content it used
- [ ] Datadog managed evaluations are enabled (no documented API: manual step printed by `l6_datadog_monitors up`)
- [x] AI Guard blocks are recorded as blocked, not as quality failures (ticket 11's hook must set `invocation_state["verity_blocked"]`)
- [x] Everything is created by provisioning scripts with teardown and works with the optional flags off
- [ ] `python -m provisioning.smoke_datadog` passes, and a grounding score appears on a Knowledge agent span in LLM Observability (the score rides the trace-agent sidecar, unlike the custom metrics)
