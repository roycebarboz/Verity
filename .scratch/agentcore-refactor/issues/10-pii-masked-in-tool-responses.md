# 10: PII masked in tool responses

**What to build:** Personal details in tool results (emails, phone numbers, addresses, card numbers) are masked by a Bedrock Guardrail before any model reads them.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] A Bedrock Guardrail with PII masking exists, with its ID in SSM
- [ ] A response interceptor on the Tool gateway passes every tool result through the Guardrail
- [ ] Seeded account data includes contact details so the masking can be seen
- [ ] Seam 2 tests with a stubbed Guardrail: PII is masked and other content passes through unchanged
- [ ] Demo: an account-details answer reaches the Account agent with contact details masked
