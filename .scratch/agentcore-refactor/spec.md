# AgentCore refactor

Status: ready-for-agent

## Problem Statement

Verity is a five-agent LangGraph pipeline that runs only on a developer's machine. It takes one ticket and returns one outcome. It can't hold a Conversation with a Customer, it doesn't remember a Customer between visits, and it can't act on a Customer's own plan or invoices. When it decides to escalate, no human ever receives anything. Its security is enforced in its own code: a Bouncer for injection and a Verifier for PII. None of this shows how Verity would run as a managed, layered agent system on AWS.

The owner wants Verity rebuilt on the AgentCore reference architecture in `pluggable-agentic-ai-framework/`. That architecture has layers for data and knowledge, inference, orchestration, security, application, observability and agent operations. The goal is first to demonstrate the full architecture end to end in Verity's own CloudOps domain, and second to make it deployable for real.

## Solution

Verity becomes a conversational support assistant for CloudOps Inc. A Customer signs in to a React chat and holds a Conversation. An AgentCore Harness reads each message, recalls what it knows about the Customer from AgentCore Memory, searches the Agent registry for specialists, and delegates work to them. There are four specialists:

- **Knowledge agent**: answers questions from the 60-doc CloudOps knowledge base.
- **Account agent**: reads the Customer's own plan and invoices.
- **Refund agent**: answers refund policy questions, checks eligibility, and records an approved Refund.
- **Escalation agent**: opens an Escalation, which hands the Conversation to a human and ends it.

Specialists reach data only through tools behind a JWT-authenticated Tool gateway. The gateway has two interceptors: an AI Guard circuit breaker backed by a risk table, and a Bedrock Guardrail that masks PII. Each specialist screens its own model and tool calls with an AI Guard hook. Datadog receives traces, cost metrics, SLOs and evaluations. Prompt versions are compared in Datadog Experiments against the deployed system.

The fixed pipeline, the local-only mode, Chroma and the local reranker all retire (ADR 0004).

## User Stories

### Customer: signing in and conversing

1. As a Customer, I want to sign in with the credentials CloudOps gave me, so that Verity knows who I am without me typing my account details.
2. As a Customer, I want to find no sign-up option, so that I'm not confused into creating an account Verity can't serve.
3. As a Customer, I want to type a question and see the reply stream in as it's written, so that I'm not left waiting on a blank screen.
4. As a Customer, I want Verity to remember what I said earlier in the same Conversation, so that I don't have to repeat myself.
5. As a Customer, I want Verity to remember my preferences from past Conversations, such as how I like to be contacted, so that I don't have to restate them.
6. As a Customer, I want to start a New conversation whenever I like, so that I can raise an unrelated problem cleanly.
7. As a Customer, I want Verity to acknowledge a preference I state without starting a workflow, so that saying "I prefer email" doesn't trigger a refund check.
8. As a Customer, I want a clear message when my session has expired, so that I know to sign in again.

### Customer: knowledge questions

9. As a Customer, I want to ask how-to questions about CloudOps (API keys, MFA, SSO, CLI, backups), so that I can fix things myself.
10. As a Customer, I want answers to troubleshooting questions about CloudOps error codes, so that I can recover from failures quickly.
11. As a Customer, I want answers on pricing, plans, tax and invoices, so that I understand what I'm paying for.
12. As a Customer, I want answers on policies (SLA, data retention, acceptable use, privacy), so that I know my rights and obligations.
13. As a Customer, I want answers that come from CloudOps documentation and not from guesswork, so that I can trust them.
14. As a Customer whose question spans several topics, I want each part answered, so that I don't have to ask again.

### Customer: account and refunds

15. As a Customer, I want to ask what plan I'm on and how I'm billed, so that I can plan changes.
16. As a Customer, I want to see my invoices, so that I can check what I've been charged.
17. As a Customer, I want to ask whether I'm eligible for a refund, so that I know before I cancel.
18. As a Customer on a monthly plan, I want to be told clearly that monthly charges aren't refundable, so that I'm not misled.
19. As a Customer on an annual plan within 12 months, I want my pro-rated refund calculated from the annual price divided by 12, so that the amount is right.
20. As a Customer, I want overage, setup and add-on charges excluded from my refund and explained, so that the amount makes sense.
21. As a Customer more than 12 months into an annual plan, I want to be told I'm outside the refund window, so that I understand why.
22. As a Customer, I want to confirm before a Refund is recorded, so that nothing is done without my agreement.
23. As a Customer, I want to be told the Refund amount and when it will arrive once it's recorded, so that I know what to expect.

### Customer: Escalation

24. As a Customer, I want to ask for a human and have a human actually take over, so that a serious problem gets real attention.
25. As a Customer, I want Verity to escalate on its own when my problem matches CloudOps escalation rules (outage, legal or compliance, security, VIP, Tier 2), so that urgent issues aren't left to the bot.
26. As a Customer, I want to be told that a human will follow up and that the Conversation is closed, so that I know what happens next.
27. As a Customer, I want the chat to refuse new messages after an Escalation, so that I don't think Verity is still working on it.

### Customer: safety and privacy

28. As a Customer, I want Verity never to show me another Customer's plan, invoices or Refunds, so that my data stays private and so does theirs.
29. As a Customer, I want my personal details masked in anything a model reads from tools, so that my data isn't exposed more than necessary.
30. As a Customer, I want a plain refusal when Verity can't do something, so that I'm not given a made-up answer.

### Support staff

31. As a support engineer, I want each Escalation recorded with the Customer, route, summary and Conversation, so that I can pick it up without asking the Customer to repeat everything.
32. As a support engineer, I want each Refund recorded with amount, months and reason, so that billing can process it.
33. As a support lead, I want the escalation route chosen from the CloudOps escalation guides, so that Escalations reach the right team.

### Security

34. As a security owner, I want every specialist's model and tool calls screened by AI Guard, so that prompt injection and jailbreaks are caught where the work happens.
35. As a security owner, I want one AI Guard block on a high-risk tool to lock that caller's high-risk tools for the rest of the session, so that a repeated attack can't eventually get through.
36. As a security owner, I want read-only tools to keep working while high-risk tools are locked, so that a lock doesn't stop the Customer getting help.
37. As a security owner, I want `process_refund` and `open_escalation` marked high risk and every other tool low risk, so that the breaker protects actions that change state.
38. As a security owner, I want the Customer's identity to come only from a verified token, so that no message, model or tool argument can claim to be a different Customer.
39. As a security owner, I want the Tool gateway to reject any call without a valid token, client and scope, so that only Verity's specialists can reach the tools.
40. As a security owner, I want tool responses passed through a Bedrock Guardrail that masks PII before any model reads them, so that the models see as little personal data as possible.
41. As a security owner, I want the risk-table lock to expire on its own, so that a lock doesn't need manual clean-up.

### Operator

42. As an operator, I want to provision every layer with idempotent scripts that I can re-run safely, so that a partial failure doesn't leave me stuck.
43. As an operator, I want a matching teardown for every provisioning script, so that I can remove everything and stop paying.
44. As an operator, I want every resource ID passed between layers through SSM under one prefix, so that layers find each other without hard-coded values.
45. As an operator, I want the Harness model and each specialist's model set in SSM, so that I can change models without changing code.
46. As an operator, I want the OpenAI key held in Secrets Manager, so that it's never in code, config files or logs.
47. As an operator, I want Datadog features my org may lack (AI Guard, the OTLP traces intake, Experiments) behind SSM flags, so that the system still runs without them.
48. As an operator, I want the knowledge base rebuilt from the docs folder by one script, so that a doc change reaches the Bedrock Knowledge Base easily.
49. As an operator, I want the three test Customers and their plans and invoices seeded by script, so that every refund rule can be demonstrated.

### Observability

50. As an operator, I want Harness traces in Datadog, so that I can see which specialists each Conversation used.
51. As an operator, I want each specialist's agent, model and tool spans in Datadog, so that I can debug a single delegation.
52. As an operator, I want per-call cost recorded per agent, so that I know what a Conversation costs and which agent costs most.
53. As an operator, I want latency and error monitors and an SLO, so that I hear about regressions before Customers do.
54. As an operator, I want AI Guard verdicts searchable in Datadog, so that I can investigate blocked attempts.
55. As a quality owner, I want a grounding judge to score whether replies are supported by the knowledge-base content they used, so that ungrounded answers are visible.

### Prompt improvement

56. As a quality owner, I want prompts stored as versioned files in the repo and published to the Config bundle, so that every prompt change is reviewable and can be rolled back.
57. As a quality owner, I want the 30-case eval set run as a Datadog experiment against the deployed Harness, so that I measure real routing and tool use, not a mock.
58. As a quality owner, I want each eval case to state the expected specialists, source docs and outcome (answered, escalated or blocked), so that each run is scored on what matters.
59. As a quality owner, I want two prompt versions compared in one experiment, so that I can decide on evidence.
60. As a quality owner, I want promotion of a winning prompt to stay a manual step, so that no experiment changes production by itself.
61. As a quality owner, I want failed and slow production Conversations added back into the dataset, so that the next comparison reflects real behaviour.

### Developer

62. As a developer, I want the tool Lambdas, the gateway interceptors and the Chat API handler covered by local unit tests that need no AWS account, so that I can change them safely.
63. As a developer, I want the refund rules tested against the refund policy's own worked example, so that the policy and the code can't drift apart.
64. As a developer, I want the README and spec to describe the AgentCore system and the PRD marked historical, so that I'm not misled by the old pipeline's docs.
65. As a developer, I want the reference framework kept out of version control, so that its account IDs and notebook artefacts never get committed.

## Implementation Decisions

### Architecture (ADR 0004)

- The AgentCore Harness is the only orchestrator. It has three tools: registry search and invoke through the IAM-authenticated Harness gateway and its Registry Lambda, plus the Code interpreter. It never calls data tools directly.
- Four specialist agents (Knowledge, Account, Refund, Escalation) are Strands A2A servers on AgentCore Runtime. Each runs with a Datadog sidecar, registers an agent card, and carries an AI Guard hook.
- The Harness runs on a Bedrock Claude model whose ID is in SSM. Specialists call OpenAI models through LiteLLM, each with its own model setting in SSM, and LiteLLM supplies per-call cost. ADR 0002 records the Harness exception.
- The LangGraph pipeline, the Bouncer, Librarian, Drafter, Verifier and Dispatcher, Chroma, the Qwen reranker, Sub-queries and Fair merge, the FastAPI backend and local-only mode are all removed. ADRs 0001 and 0003 are superseded.

### Tools behind the Tool gateway

Each tool Lambda follows the Gateway contract: the event carries the tool arguments, and the Gateway context names the tool being called.

- **KB tools**: `search_kb(query)` makes one Bedrock Knowledge Base retrieve call and returns the top results with source document names. The agent calls it again if it needs more.
- **Account tools**: `check_account_details(identity)` returns plan, billing cycle (monthly or annual), plan start date, annual or monthly price, and invoices, each with a charge type.
- **Refund tools**:
  - `refund_policy(question)` runs a KB retrieve limited to policy documents.
  - `check_eligible(identity)` applies the rules from the refund policy:
    - Monthly plans are never eligible.
    - Annual plans are eligible within 12 months of the start date, for the unused full months.
    - Overage, setup and add-on charges are always excluded.
    - Accounts suspended under the acceptable use policy are not eligible.
    - The result is eligible or not, a reason, the months remaining, and the annual price.
  - `process_refund(identity, months, amount, reason)` writes a Refund record and returns its ID and expected timing. It refuses if eligibility doesn't hold or the amount doesn't match months × (annual price ÷ 12).
- **Escalation tools**: `open_escalation(identity, route, summary)` writes an Escalation record keyed by the Conversation, and marks that Conversation closed. The route is one of: Tier 2, engineering, legal and compliance, outage communication, VIP.
- The Harness uses the Code interpreter for refund arithmetic. `process_refund` independently re-checks the amount.

### Customer identity and ownership

- One Cognito user is one Customer, identified by a `customer_id` claim. Self sign-up is disabled.
- The Chat API takes the Customer and the Conversation only from the verified Cognito token and its own session handling, never from the request body.
- The Chat API issues a short-lived signed identity assertion naming the Customer and the Conversation, and includes it in what it sends to the Harness. The Harness and agents pass it through as the `identity` argument to every data tool.
- Every data Lambda verifies the signature and expiry and uses only the Customer named in the assertion. A model-supplied Customer ID is never trusted.
- A missing, expired or forged assertion is refused.

### Security interceptors and risk table

- **Request interceptor (AI Guard circuit breaker)**: reads the caller's lock row from the risk table with a consistent read. If the row is locked and the tool is high risk, it returns 403 before the Lambda runs. It fails open if the table can't be read, as in the reference.
- **AI Guard hook**: when AI Guard blocks a high-risk tool call, the hook writes a lock row with an expiry so it clears itself.
- **Risk mapping**: `process_refund` and `open_escalation` are high risk. `search_kb`, `check_account_details`, `check_eligible` and `refund_policy` are low risk.
- **Response interceptor**: passes tool output through a Bedrock Guardrail that masks email, phone, address, card numbers and similar PII.

### Chat API

- API Gateway with a Cognito authorizer, in front of a response-streaming Lambda that invokes the Harness and streams Server-Sent Events to the browser.
- The Harness is invoked with `actorId` set to the Customer, for long-term Memory, and the session set to the Conversation.
- A New conversation starts a new session ID. A message for a Conversation that has an Escalation is refused with a "closed" response, without calling the Harness.

### Data

- DynamoDB tables: Accounts (plan, billing cycle, start date, price), Invoices (per Customer, with charge type), Refunds, Escalations, and the risk table.
- Three seeded Customers:
  - Starter, monthly.
  - Professional, annual, 8 months in.
  - Professional, annual, 13 months in, with an overage invoice.
- Enterprise is not seeded.
- The Bedrock Knowledge Base holds all 60 CloudOps docs from S3. Changing the embedding model means re-syncing the KB.
- Fix the refund policy's worked example so it matches its own formula and the pricing doc: Professional annual is $5,389 a year, so 4 unused months refund 4 × $449.10 = $1,796.40.

### Prompts and Config bundle

- Each agent's and the Harness's prompt is a versioned file in the repo. The provisioning script publishes them to the AgentCore Config bundle.
- Agents read their prompt version from the bundle at start-up. Promoting a version to the Harness is a manual step.

### Provisioning

- Idempotent Python scripts, one or more per layer from L1 to L7, each with a matching teardown. They use the same boto3 calls as the reference notebooks and pass resource IDs through SSM under one Verity prefix.
- Default region is `us-east-1`. The OpenAI key is in Secrets Manager.
- SSM feature flags for AI Guard, the Datadog OTLP traces intake and Datadog Experiments. With a flag off, that part is skipped and nothing else breaks.

### Frontend

- The React app becomes a chat: Cognito sign-in (no sign-up), streaming replies, a New conversation button, and a closed state after Escalation.
- The pipeline timeline, agent cards and metrics footer are removed, and no agent trace is shown.
- Hosted on S3 behind CloudFront.

### Observability and evals

- The Harness exports traces by OTLP to Datadog (behind its flag). Specialists use the ddtrace sidecar with LLM Observability.
- Per-agent cost and latency are custom metrics, with monitors and an SLO.
- Datadog Evaluations include a grounding judge and the managed evaluators. AI Guard blocks are recorded as blocked, not as quality failures.
- The eval set is converted into a Datadog Experiments dataset. Each case has a first Customer message, the expected specialists, the expected source docs, and the expected outcome (answered, escalated or blocked).
- Pass rate, Bouncer complexity accuracy and Librarian precision/recall@5 from the old pipeline are retired and not compared with the new numbers.

### Repo

- New top-level areas: agents, tool Lambdas, prompts, infra scripts, Chat API, frontend, evals, plus the unchanged KB docs.
- The old backend, its tests, and the Chroma ingest and old eval scripts are removed.
- `PRD.md` gets a historical banner and the README is rewritten.
- `pluggable-agentic-ai-framework/` is added to `.gitignore`.

## Testing Decisions

- **What makes a good test:** it drives a module through its public entry point with a realistic input event and asserts on what an outside observer sees: the response body or status, the records written, and the SSE frames emitted. Fake only the external service at the boundary. Never assert on internal helpers or call order. This follows the existing style in `backend/tests`, for example `test_verifier_pii.py`, which runs the real logic with only the LLM call faked.
- **Seam 1, the Tool Gateway contract (all tool Lambdas):**
  - Call each handler with the event the Gateway sends.
  - DynamoDB is faked with `moto`, and the Bedrock KB client is stubbed.
  - Account Lambda: returns only the asserted Customer's data, and refuses a missing, expired or forged identity assertion.
  - Refund Lambda:
    - Monthly plans are never eligible.
    - An annual plan 8 months in is eligible for 4 months and $1,796.40.
    - An annual plan more than 12 months in is not eligible.
    - Overage invoices are excluded.
    - `process_refund` writes a Refund record and refuses a wrong amount or an ineligible account.
  - Escalation Lambda: writes the record and marks the Conversation closed.
  - KB Lambda: returns results with their sources.
- **Seam 2, the Gateway interceptor contract:**
  - The request interceptor allows when there's no lock, blocks a high-risk tool with 403 when locked, allows low-risk tools while locked, ignores expired locks, and fails open when the table can't be read.
  - The response interceptor masks PII using a stubbed Guardrail.
  - The risk table uses `moto`, and AI Guard and Bedrock are stubbed.
- **Seam 3, the Chat API handler:**
  - Input is an API Gateway event carrying Cognito authorizer claims. The Harness client is faked.
  - Assert that the Customer comes from the claims and not the body.
  - Assert that the identity assertion is signed and names the Customer and the Conversation.
  - Assert that a New conversation gets a new session ID.
  - Assert that a closed (escalated) Conversation is refused without calling the Harness.
  - Assert that Harness output is framed as SSE events.
- **System level, not pytest:** Datadog experiments over the converted eval dataset, run against the deployed Harness, cover routing, grounding, Escalation and blocking behaviour.
- `moto` is added as a dev dependency. No unit test needs AWS credentials or network access.

## Out of Scope

- Self sign-up, Customer-as-organisation tenancy, and Enterprise plans.
- Refunds outside the refund policy, such as discretionary refunds and SLA credits.
- Changing plans, cancelling subscriptions, or any write other than recording Refunds and Escalations.
- A human-agent console for working Escalations. They are only recorded.
- Showing agent traces or pipeline state in the UI.
- End-to-end tracing across the Tool gateway and Lambdas.
- Automatic promotion of prompt versions.
- Keeping a local, credential-free run mode.
- Multi-region deployment and CI/CD pipelines.

## Further Notes

- Glossary terms used here (Conversation, Customer, Escalation, Refund) are defined in `GLOSSARY.md`. Agents, gateways and interceptors are implementation names, not domain terms.
- The signed identity assertion closes a gap in the reference architecture, where a model-written Customer ID reaches the Lambdas unchecked. It's the one deliberate deviation from the reference's tool contracts.
- Datadog AI Guard, the OTLP traces intake (preview, allowlisted) and Experiments may need entitlement on the `us5.datadoghq.com` org. Build them all, behind their flags.
- The reference framework provisions from SageMaker notebooks. Port its boto3 calls, but don't copy its hard-coded account IDs, role ARNs or SageMaker paths.
