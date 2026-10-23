# 09: Escalation hands the Conversation to a human

**What to build:** When a Customer asks for a person, or their problem matches CloudOps escalation rules, Verity opens an Escalation, tells them a human will follow up, and closes the Conversation.

**Blocked by:** 06

**Status:** ready-for-agent

- [ ] The Escalation agent is deployed and registered; its prompt draws on the five escalation guides to choose a route: Tier 2, engineering, legal and compliance, outage communication, or VIP
- [ ] `open_escalation(identity, route, summary)` writes an Escalation record (Customer, route, summary, Conversation) and marks the Conversation closed
- [ ] The Chat API refuses messages to a closed Conversation with a "closed" response, without invoking the Harness
- [ ] The chat shows a closed state that offers only New conversation
- [ ] Seam 1 tests (with moto) for the record and the closed flag; seam 3 test that a closed Conversation is refused without calling the Harness
- [ ] Demo: an outage complaint ends in an Escalation and a closed chat
