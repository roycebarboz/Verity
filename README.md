# Verity — The Citation-Grounded Support Triage Copilot

Verity is a **five-agent customer-support triage system**. Each incoming ticket is
classified, retrieved against a knowledge base, drafted, verified, and routed by a
chain of specialized AI agents — and **every customer-facing response is grounded in
retrieved internal documentation**, PII-screened, and injection-checked.

This README covers running Verity on your own machine.

---

## Try Verity (deployed on AWS)

**Chat app: <https://d2634yszrcahzp.cloudfront.net>** (CloudFront, `us-east-1`). The URL is also in
SSM at `/verity/l5/frontend_url`. There is no sign-up; sign in as one of the seeded Customers.

| Username | Plan | Good for trying |
|---|---|---|
| `starter@cloudops.example` | Starter, monthly | Monthly charges are never refundable |
| `pro8@cloudops.example` | Professional, annual, 8 months in | Eligible: 4 unused months = $1,796.40 |
| `pro13@cloudops.example` | Professional, annual, 13 months in, with an overage invoice | Outside the 12-month refund window |

The password is whatever `VERITY_DEMO_PASSWORD` was set to when `provisioning.l5_chat_api up` ran
(it is not stored in the repo). Re-run that command with a new value to change it.

The five-agent LangGraph pipeline that used to live here — Bouncer, Librarian, Drafter,
Verifier, Dispatcher — is retired, along with its local-only mode, Chroma and the local
reranker. Verity is now a conversational assistant built on the AgentCore reference
architecture. See [ADR 0004](docs/adr/0004-agentcore-harness-replaces-triage-pipeline.md)
for why, and [`.scratch/agentcore-refactor/spec.md`](.scratch/agentcore-refactor/spec.md)
for the full current design and user stories. `PRD.md` describes the retired pipeline and
is kept only as history.

---

## Agent Architecture

A Customer signs in to the React chat and holds a **Conversation**. An **AgentCore
Harness** — the only orchestrator — reads each message, recalls what it knows about the
Customer from **AgentCore Memory**, searches the **Agent registry** for specialists, and
delegates work to them over A2A. Agents never reach data directly: every tool call goes
through a JWT-authenticated **Tool Gateway** with two interceptors.

| Component | Responsibility | Model / tech |
|---|---|---|
| **Harness** | Only orchestrator; finds and invokes specialists via the Agent registry; holds per-Customer long-term Memory; does refund arithmetic with its Code interpreter | Bedrock Claude (model ID in SSM) |
| **Knowledge agent** | Answers CloudOps questions from the 60-doc knowledge base, naming sources | OpenAI via LiteLLM |
| **Account agent** | Reads the signed-in Customer's own plan, billing cycle and invoices | OpenAI via LiteLLM |
| **Refund agent** | Answers refund-policy questions, checks eligibility, records an approved Refund | OpenAI via LiteLLM |
| **Escalation agent** | Picks a route from the escalation guides, opens an Escalation and closes the Conversation | OpenAI via LiteLLM |

Each specialist is a Strands agent served over A2A on **AgentCore Runtime**, with a
Datadog sidecar and its own agent card in the registry. Every specialist model call goes
through [LiteLLM](https://github.com/BerriAI/litellm); the Harness is the one explicit
exception to that rule in [ADR 0002](docs/adr/0002-litellm-for-all-model-calls.md), since
AgentCore Harness only runs Bedrock models.

**Identity:** the Chat API takes the Customer and Conversation only from the verified
Cognito token, never the request body, and issues a short-lived signed identity
assertion. That assertion rides as A2A message metadata — never a tool argument a model
could write or copy wrong — and every data Lambda verifies its signature before acting
for the Customer it names.

**Tool Gateway security:** two interceptors sit in front of every tool call.
- **AI Guard circuit breaker** (request interceptor, behind the `ai_guard` flag): a block
  on a high-risk tool (`process_refund`, `open_escalation`) locks that caller's high-risk
  tools for a TTL, read from a DynamoDB risk table; read-only tools keep working while
  locked. Each specialist also screens its own model and tool calls with an AI Guard
  hook.
- **PII masking** (response interceptor): every tool result passes through a Bedrock
  Guardrail that anonymizes email, phone, address, card and bank-account numbers before
  any model reads it.

## Observability

Specialists run with a Datadog sidecar (APM + LLM Observability); the Harness's trace
joins theirs so one Conversation is one trace (OTLP export is behind the `otlp_traces`
flag). Per-agent cost and latency are custom metrics
([`agents/specialist/telemetry.py`](agents/specialist/telemetry.py)) backing latency/error
monitors and an availability SLO — AI Guard blocks are tagged `blocked` and excluded from
both. A grounding judge scores whether a reply is actually supported by the
knowledge-base content the agent used. Prompt versions are compared with Datadog
Experiments (behind the `experiments` flag) over the eval dataset in
[`data/evals/`](data/evals/), run against the deployed Harness; promoting a winning
prompt stays a manual edit of `prompts/active.json` followed by re-running
`l7_config_bundle`.

---

## Repository Layout

```
agents/          Specialist agents — knowledge, account, refund, escalation (Strands/A2A)
                 agents/specialist/ holds what's shared: server, gateway client, identity,
                 cost, telemetry, tracing
tools/           Tool Lambdas behind the Tool Gateway: kb, account, refund, escalation,
                 registry, pii_interceptor
chat_api/        Node Lambda behind API Gateway: Cognito-authenticated, streams the
                 Harness's reply as SSE
frontend/        Vite + React + TypeScript + Tailwind chat UI
provisioning/    Idempotent up/down scripts, one or more per layer, L0 (flags) through L7
                 (Config bundle)
prompts/         Versioned per-agent prompts (`<agent>_<version>.md`) + `active.json`
data/kb/         60 synthetic CloudOps knowledge-base markdown documents
data/evals/      30 annotated eval cases, used for Datadog Experiments (see Observability)
docs/adr/        Architecture decisions
backend/tests/   Seam-level unit tests: tool Lambdas, Gateway interceptors, Chat API handler
```

Further reading: [`.scratch/agentcore-refactor/spec.md`](.scratch/agentcore-refactor/spec.md)
(current design and user stories), [`PRD.md`](PRD.md) (historical — the retired pipeline),
[`GLOSSARY.md`](GLOSSARY.md) (domain vocabulary), [`docs/adr/`](docs/adr/) (architecture
decisions).

---

## Deploying

Nothing runs locally. The Harness, Memory, Agent registry and Tool Gateway are all
AWS-managed, so there is no local-only mode — every layer below is provisioned, idempotent
`up`/`down` scripts you run against your own AWS account.

Prerequisites: AWS credentials for `us-east-1` (the default region), Python 3.11, an
OpenAI API key, and — optionally — a Datadog API key and application key.

```bash
cd backend && pip install -e ".[provision]"
```

Bring layers up in this order (each needs the ones before it; resource IDs cross layers
through SSM under `/verity/...`, never hard-coded):

```bash
python -m provisioning.bootstrap up                                  # L0: feature flags

python -m provisioning.l1_accounts up                                 # L1: tables, seeded Customers, identity key
python -m provisioning.l1_knowledge_base up                           # L1: S3 docs + Bedrock Knowledge Base

OPENAI_API_KEY=sk-... python -m provisioning.l2_inference up          # L2: per-agent models + OpenAI key

python -m provisioning.l3_tool_gateway up                             # L3: Cognito pool + KB tool + JWT gateway
python -m provisioning.l3_account_tools up                            # L3: Account tool Lambda
python -m provisioning.l3_refund_tools up                             # L3: Refund tool Lambda
python -m provisioning.l3_escalation_tools up                         # L3: Escalation tool Lambda
python -m provisioning.l3_registry up                                 # L3: Agent registry

DD_API_KEY=... python -m provisioning.l6_datadog up                   # L6: Datadog key + site
python -m provisioning.l7_config_bundle up                            # L7: publish prompts/ to the Config bundle

python -m provisioning.l3_knowledge_agent up                          # L3: specialists on AgentCore Runtime
python -m provisioning.l3_account_agent up
python -m provisioning.l3_refund_agent up
python -m provisioning.l3_escalation_agent up
python -m provisioning.l3_harness_gateway up                          # L3: IAM gateway + Registry Lambda
python -m provisioning.l3_harness up                                  # L3: AgentCore Memory + the Harness

python -m provisioning.l4_pii_guard up                                # L4: PII Guardrail + response interceptor

VERITY_DEMO_PASSWORD=... python -m provisioning.l5_chat_api up        # L5: Cognito logins + streaming Chat API
python -m provisioning.l5_frontend up                                 # L5: build + upload the React chat
```

`l5_frontend up` prints the CloudFront URL (also written to SSM
`/verity/l5/frontend_url`). Once everything above is up, you can also stand up the
latency/error monitors and SLO:

```bash
DD_API_KEY=... DD_APP_KEY=... python -m provisioning.l6_datadog_monitors up
```

**Feature flags** (SSM `/verity/flags/<name>`, default `false`; each is safe to leave off
— that part is skipped and nothing else breaks):

| Flag | Enables |
|---|---|
| `ai_guard` | The AI Guard circuit breaker and per-call hook |
| `otlp_traces` | The Harness's OTLP trace export to Datadog |
| `experiments` | Datadog Experiments over the eval dataset |

```bash
aws ssm put-parameter --name /verity/flags/ai_guard --value true --overwrite
```

**Tearing down:** run each layer's `down`, roughly in reverse. Specialists must come down
before `l3_registry` (a registry holding records can't be deleted), and `l3_harness`
before `l3_harness_gateway`.

## Running the tests

Unit tests need no AWS credentials or network access — every AWS client is stubbed with
`moto` or `botocore.stub.Stubber`.

```bash
cd backend
pip install -e ".[dev]"
pytest                      # tool Lambdas, Gateway interceptors, Chat API handler, trace-context join

cd ../chat_api
npm install
npm test                    # Node unit tests for the chat Lambda
```

## Operating the deployed system

```bash
# Ask the deployed Harness one question as a seeded Customer, and stream the answer
python -m provisioning.invoke_harness --customer pro8@cloudops.example "Am I eligible for a refund?"

# Direct smoke checks against one deployed piece
python -m provisioning.smoke_knowledge_agent "How do I rotate my API key?"
python -m provisioning.smoke_tool_gateway
python -m provisioning.smoke_datadog
```
