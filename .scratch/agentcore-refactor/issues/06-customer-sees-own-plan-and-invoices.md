# 06: Customer sees their own plan and invoices

**What to build:** A signed-in Customer asks about their plan, billing or invoices and sees only their own data. Nothing a model writes can make Verity read another Customer's data.

**Blocked by:** 05

**Status:** ready-for-agent

- [ ] DynamoDB Accounts and Invoices tables exist and are seeded for the three Customers (Starter monthly; Professional annual 8 months in; Professional annual 13 months in with an overage invoice). Every invoice has a charge type
- [ ] The Chat API issues a short-lived signed identity assertion naming the Customer and the Conversation, and includes it in what it sends to the Harness
- [ ] The Account Lambda serves `check_account_details(identity)`: it verifies the signature and expiry, uses only the Customer named in it, and refuses a missing, expired or forged assertion
- [ ] The Account agent is deployed from the template and registered; it passes the assertion through unchanged
- [ ] Seam 1 tests (with moto): own data returned; forged, expired and missing assertions refused. Seam 3 tests: the assertion is signed and names the Customer and the Conversation
- [ ] Demo: each seeded Customer asks "what plan am I on?" and sees only their own answer
