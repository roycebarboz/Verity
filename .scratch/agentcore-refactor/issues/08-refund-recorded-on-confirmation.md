# 08: Customer confirms and the Refund is recorded

**What to build:** After an eligible Customer confirms, Verity records the Refund and tells them the amount and when it will arrive. It never records a Refund that is ineligible or wrongly calculated.

**Blocked by:** 07

**Status:** ready-for-agent

- [x] A DynamoDB Refunds table exists
- [x] `process_refund(identity, months, amount, reason)` re-checks eligibility, checks that the amount equals months × (annual price ÷ 12), writes a Refund record, and returns its ID and expected timing
- [x] The Refund agent and Harness prompts require the Customer's explicit confirmation before `process_refund`
- [x] Seam 1 tests: the Refund is written for an eligible Customer; a wrong amount, an ineligible Customer and a bad assertion are each refused with nothing written
- [ ] Demo: the 8-months-in Customer confirms and receives a Refund ID for $1,796.40
