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
| Pipeline pass rate | 71.0% | 83.9% |
| Injection detection | 100% | 100% |
| PII leaks | 0 | 0 |
| Retrieval precision@5 | N/A | 0.563 |
| Retrieval recall@5 | 0.722 (misses 0.8 target) | 0.840 (meets target) |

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
