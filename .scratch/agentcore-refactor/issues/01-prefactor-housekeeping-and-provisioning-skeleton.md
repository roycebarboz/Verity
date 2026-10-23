# 01: Prefactor: repo housekeeping and provisioning skeleton

**What to build:** Get the repo ready for the AgentCore build without changing anything a Customer sees. The reference framework stays out of version control, the old PRD is marked historical, the refund policy's worked example matches its own formula, and there is a shared pattern that every later provisioning script and test follows.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `pluggable-agentic-ai-framework/` is ignored by git
- [ ] `PRD.md` opens with a banner saying it describes the retired pipeline and pointing to the spec and ADR 0004
- [ ] The refund policy's worked example uses the annual price ÷ 12 (Professional annual $5,389 → 4 months = $1,796.40) and agrees with the pricing doc
- [ ] A provisioning skeleton exists: idempotent create and matching teardown steps, one SSM prefix for Verity, a default region of `us-east-1`, and feature flags (AI Guard, OTLP traces intake, Experiments) read from SSM
- [ ] A pytest setup with `moto` as a dev dependency runs a sample test with no AWS credentials and no network
- [ ] The existing backend still works; nothing is deleted yet
