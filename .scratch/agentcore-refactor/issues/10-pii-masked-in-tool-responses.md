# 10: PII masked in tool responses

**What to build:** Personal details in tool results (emails, phone numbers, addresses, card numbers) are masked by a Bedrock Guardrail before any model reads them.

**Blocked by:** 06

**Status:** ready-for-agent

- [x] A Bedrock Guardrail with PII masking exists, with its ID in SSM
- [x] A response interceptor on the Tool gateway passes every tool result through the Guardrail
- [x] Seeded account data includes contact details so the masking can be seen
- [x] Seam 2 tests with a stubbed Guardrail: PII is masked and other content passes through unchanged
- [ ] Demo: an account-details answer reaches the Account agent with contact details masked

## Comments

Built: `provisioning/l4_pii_guard.py` (Guardrail, interceptor Lambda, gateway wiring), `tools/pii_interceptor/handler.py`, contact details in the seed and the Account tool. The interceptor fails closed: if the Guardrail can't be reached the result is withheld. The demo needs `python -m provisioning.l1_accounts up` (re-seed) and `python -m provisioning.l4_pii_guard up` against a live account, which hasn't been run.
