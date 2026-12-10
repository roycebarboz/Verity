# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

CloudOps Inc. Customers who sign in to the Verity chat app (Cognito, seeded demo accounts) and hold a Conversation about their plan, invoices, billing and refunds. Verity remembers each Customer across Conversations and only reads or changes that Customer's own plan and invoices. Human support agents who take over an Escalation work outside this UI and are out of scope.

## Product Purpose

Verity is a customer support assistant for CloudOps Inc. A Customer holds a Conversation with it. Verity answers from knowledge-base content or hands the Conversation to a human (Escalation). Success is a correct, verifiable answer, or a clean handoff when Verity should not answer.

## Positioning

Every customer-facing answer is grounded in retrieved CloudOps documentation and citation-backed. PII is masked in tool responses, and Verity escalates to a human instead of guessing. A generic LLM chatbot cannot truthfully make that claim.

## Operating Context

- Deployed on AWS (CloudFront frontend, us-east-1) with an AgentCore-based agent architecture (see `docs/adr/0004-agentcore-harness-replaces-triage-pipeline.md` and `.scratch/agentcore-refactor/spec.md`).
- Responses stream to the UI over SSE.
- Seeded demo Customers: Starter (monthly), Professional annual 8 months in (refund-eligible), Professional annual 13 months in (outside the 12-month refund window).
- Observability in Datadog (cost, latency, grounding quality).

## Capabilities and Constraints

- Domain terms are fixed in `GLOSSARY.md`: Conversation (not ticket, session or chat), Customer (not user, client or account), Escalation (not handoff or transfer), Refund (unused full months of an annual plan only; monthly plans, overages, setup fees and add-ons are never refunded).
- Existing stack stays: React 18, Vite, Tailwind, TypeScript; Cognito auth; SSE streaming.
- Single-context docs: `GLOSSARY.md` and `docs/adr/`. Specs and issues live under `.scratch/<feature>/`.

## Brand Commitments

The product name "Verity" is fixed, in the CloudOps Inc. customer-support context. No other brand assets or visual references have been made binding.

## Evidence on Hand

- Real eval results in `eval_results/` and README (from the retired pipeline).
- Live deployment with seeded Customers.
- `mock_design.html` exists in the repo as a prior design artifact; it has not been confirmed as binding.
- No testimonials, customer logos or press. Do not fabricate them.

## Product Principles

1. Verifiability over fluency: show where an answer came from.
2. Escalate rather than guess; an Escalation is a designed outcome, not a failure state.
3. A Customer sees only their own data, and private details stay masked.
4. Use the domain vocabulary from GLOSSARY.md in all UI copy.

## Accessibility & Inclusion

WCAG 2.1 AA is the required standard.
