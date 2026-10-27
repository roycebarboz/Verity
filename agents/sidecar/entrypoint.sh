#!/bin/bash
# Container entrypoint for a specialist agent: reads the Datadog key from Secrets Manager,
# configures the in-container trace-agent, then starts it and the agent under supervisord.
# Nothing account-specific is baked in; the deploy sets AGENT_MODULE, DD_SERVICE, DD_ENV,
# DD_SITE and DD_API_KEY_SECRET in the runtime environment.
set -euo pipefail

if [[ -z "${AGENT_MODULE:-}" ]]; then
  echo "ERROR: AGENT_MODULE not set (expected e.g. agents.knowledge.agent)." >&2
  exit 1
fi

DD_API_KEY="$(python - <<PY
import boto3
print(boto3.client("secretsmanager").get_secret_value(SecretId="${DD_API_KEY_SECRET:?}")["SecretString"])
PY
)"
export DD_API_KEY

export AGENT_HOST="${AGENT_HOST:-0.0.0.0}"  # AgentCore reaches the container on all interfaces
export DD_SERVICE="${DD_SERVICE:-verity-agent}"
export DD_ENV="${DD_ENV:-dev}"
export DD_SITE="${DD_SITE:-us5.datadoghq.com}"
export DD_TRACE_ENABLED=true
export DD_AGENT_HOST=localhost
export DD_TRACE_AGENT_PORT=8126
export DD_TRACE_AGENT_URL="http://localhost:8126"
# cost.py opens the model spans itself so LiteLLM's cost is on them.
export DD_TRACE_LITELLM_ENABLED=false
# Our package is named `agents`, which shadows the OpenAI Agents SDK package ddtrace patches.
export DD_TRACE_OPENAI_AGENTS_ENABLED=false

cat > /etc/datadog-agent/datadog.yaml << EOF2
api_key: ${DD_API_KEY}
site: ${DD_SITE}
hostname: ${DD_SERVICE}
tags:
  - env:${DD_ENV}
  - service:${DD_SERVICE}
apm_config:
  enabled: true
  apm_non_local_traffic: false
  receiver_port: 8126
evp_proxy_config:
  enabled: true
EOF2

echo "starting ${AGENT_MODULE} (service=${DD_SERVICE} site=${DD_SITE})"
exec /usr/bin/supervisord -c /etc/supervisor/conf.d/supervisord.conf
