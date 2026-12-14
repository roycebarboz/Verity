# Verity — The Citation-Grounded Support Copilot

Verity is a conversational customer-support copilot for a fictional cloud company,
CloudOps. A Customer signs in and chats with it: questions about CloudOps policy are
answered from retrieved, cited internal documentation, while account and refund answers
come from the Customer's own live data — with PII masked and identity enforced in code
rather than trusted from the conversation.

This README covers running Verity on your own AWS account; there is no hosted demo.

---

## From a LangGraph pipeline to an AgentCore conversation

Verity started as a five-agent **LangGraph** pipeline — Bouncer, Librarian, Drafter,
Verifier, Dispatcher — that triaged one support ticket at a time (email, web or chat)
through a fixed sequence: classify and screen for prompt injection, retrieve from a
local Chroma index (optionally reranked by a local Qwen3-Reranker-0.6B model), draft a
grounded reply, verify it for PII and citation coverage, then dispatch it as sent or
escalated.

Retrieval quality in that pipeline was measured, not guessed at: a 30-ticket eval set
([`data/evals/eval_set.json`](data/evals/eval_set.json)) with annotated expected source
documents drove `scripts/run_eval.py`, which scores every run on **precision@5** (the
share of the 5 retrieved chunks that came from an expected document) and **recall@5**
(the share of expected documents with at least one chunk among those 5), alongside a
pipeline pass rate, a prompt-injection detection rate and a PII-leak count, against
fixed targets (precision@5 ≥ 0.40, recall@5 ≥ 0.80, pass rate ≥ 60%, zero PII leaks,
100% injection detection). That harness is what retrieval-tuning decisions were
actually checked against — round-robin merging of sub-query results instead of sorting
everything by score, so one sub-query can't take every slot
([ADR 0001](docs/adr/0001-fair-merge-over-score-sort.md)), and shipping with the Qwen
reranker on by default locally but off in production, where it doesn't fit the Fargate
task and its eval results are kept separate by reranker mode so the two are never
compared by accident
([ADR 0003](docs/adr/0003-rerank-on-by-default-off-in-production.md)):

| Metric | Baseline (no reranker) | With reranker |
|---|---|---|
| Pipeline pass rate | 71.0% | 83.9% |
| Injection detection | 100% | 100% |
| PII leaks | 0 | 0 |
| Retrieval precision@5 | N/A (not yet tracked) | 0.563 |
| Retrieval recall@5 | 0.722 (misses 0.8 target) | 0.840 (meets target) |

That pipeline is now retired, along with its local-only mode, Chroma and the local
reranker. Verity moved to the AgentCore reference architecture described below — a
conversational Harness that discovers and delegates to specialist A2A agents — to
exercise AWS's full layered agentic stack end to end, not because the LangGraph
pipeline's retrieval numbers were failing
([ADR 0004](docs/adr/0004-agentcore-harness-replaces-triage-pipeline.md)). Retrieval
itself moved from the local Chroma index to a managed Bedrock Knowledge Base, queried
directly by the Refund and Escalation tools; judging reply quality moved from this
offline precision@5/recall@5 harness to an asynchronous grounding judge submitting
Datadog Evaluations on live traffic (see Observability, below) — Datadog Experiments
over the same eval set was the planned next step, but is not implemented yet.

`scripts/run_eval.py`, `eval_one.py` and `stress_test.py` are kept as history: they
still define and compute these metrics, but nothing currently serves the `/triage`
endpoint they call, since the LangGraph pipeline's code no longer exists. `PRD.md` is
the fuller historical spec of that pipeline, kept for reference only.

---

## Agent Architecture

![Verity system architecture](docs/architecture/system-architecture.png)

A Customer signs in to the React chat and holds a **Conversation**. An **AgentCore
Harness** — the only orchestrator — reads each message, recalls what it knows about the
Customer from **AgentCore Memory**, searches the **Agent registry** for specialists, and
delegates work to them over A2A. Agents never reach data directly: every tool call goes
through a JWT-authenticated **Tool Gateway** with a response interceptor.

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

**Tool Gateway security:** a response interceptor sits in front of every tool call's
result — **PII masking**: every tool result passes through a Bedrock Guardrail that
anonymizes email, phone, address, card and bank-account numbers before any model reads
it; a Guardrail failure withholds the result rather than letting unmasked data through.

An `ai_guard` feature flag and a `blocked` invocation status are reserved, in SSM and in
the telemetry schema, for a planned request-interceptor circuit breaker and per-call AI
Guard hook. As of this writing neither is wired into any specialist or the Tool Gateway
— the flag currently changes nothing.

## Observability

Specialists run with a Datadog sidecar (APM + LLM Observability); the Harness's trace
joins theirs so one Conversation is one trace (OTLP export is behind the `otlp_traces`
flag). Per-agent cost and latency are custom metrics
([`backend/agents/specialist/telemetry.py`](backend/agents/specialist/telemetry.py)) backing latency/error
monitors and an availability SLO that already exclude a reserved `blocked` status, ready
for the planned AI Guard hook above to use. A grounding judge scores whether a reply is actually supported by the
knowledge-base content the agent used. Prompt versions are meant to be compared with
Datadog Experiments (behind the `experiments` flag) over the eval dataset in
[`data/evals/`](data/evals/), run against the deployed Harness — like `ai_guard`, that
flag is reserved and nothing yet converts the eval set into a dataset or runs the
comparison. Promoting a winning prompt stays a manual edit of `prompts/active.json`
followed by re-running `l7_config_bundle`.

---

## Repository Layout

```
backend/agents/        Specialist agents — knowledge, account, refund, escalation (Strands/A2A)
                       agents/specialist/ holds what's shared: server, gateway client,
                       identity, cost, telemetry, tracing
backend/tools/         Tool Lambdas behind the Tool Gateway: kb, account, refund, escalation,
                       registry, pii_interceptor
backend/provisioning/  Idempotent up/down scripts, one or more per layer, L0 (flags) through
                       L7 (Config bundle)
backend/tests/         Seam-level unit tests: tool Lambdas, Gateway interceptors, Chat API
                       handler
chat_api/              Node Lambda behind API Gateway: Cognito-authenticated, streams the
                       Harness's reply as SSE
frontend/              Vite + React + TypeScript + Tailwind chat UI
prompts/               Versioned per-agent prompts (`<agent>_<version>.md`) + `active.json`
data/kb/               60 synthetic CloudOps knowledge-base markdown documents
data/evals/            30 annotated eval cases from the retired LangGraph pipeline's eval
                       harness (see "From a LangGraph pipeline...", above); reserved for
                       Datadog Experiments, not yet wired up
docs/adr/              Architecture decisions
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
`/verity/l5/frontend_url`). There is no sign-up; sign in as one of the seeded Customers:

| Username | Plan | Good for trying |
|---|---|---|
| `starter@cloudops.example` | Starter, monthly | Monthly charges are never refundable |
| `pro8@cloudops.example` | Professional, annual, 8 months in | Eligible: 4 unused months = $1,796.40 |
| `pro13@cloudops.example` | Professional, annual, 13 months in, with an overage invoice | Outside the 12-month refund window |

The password is whatever `VERITY_DEMO_PASSWORD` was set to when `l5_chat_api up` ran
(it is not stored in the repo). Re-run that command with a new value to change it.

Once everything above is up, you can also stand up the latency/error monitors and SLO:

```bash
DD_API_KEY=... DD_APP_KEY=... python -m provisioning.l6_datadog_monitors up
```

**Feature flags** (SSM `/verity/flags/<name>`, default `false`; each is safe to leave off
— that part is skipped and nothing else breaks):

| Flag | Enables |
|---|---|
| `ai_guard` | Reserved for a planned AI Guard circuit breaker and per-call hook — not yet implemented |
| `otlp_traces` | The Harness's OTLP trace export to Datadog |
| `experiments` | Reserved for Datadog Experiments over the eval dataset — not yet implemented |

```bash
aws ssm put-parameter --name /verity/flags/otlp_traces --value true --overwrite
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
