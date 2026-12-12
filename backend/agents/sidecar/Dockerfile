# Specialist agent image: the A2A agent plus a Datadog trace-agent sidecar, run by supervisord.
#
# Provisioning stages this file, agents/ and nothing else into a clean build directory and
# deploys from there (the AgentCore starter toolkit prefers a Dockerfile in the build root).
#
# The trace-agent is harvested from a full Datadog Agent install so the image stays small
# (AgentCore caps images at 2 GB). ADOT is not installed: ddtrace would collide with it.

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS ddsource
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# Pinned: a newer trace-agent can change what it needs at start-up (7.8x needs IPC credentials,
# see entrypoint.sh). Bump on purpose and check the runtime logs for "trace-agent ready".
RUN DD_API_KEY=placeholder DD_INSTALL_ONLY=true DD_AGENT_MAJOR_VERSION=7 DD_AGENT_MINOR_VERSION=85.0 \
    bash -c "$(curl -L https://s3.amazonaws.com/dd-agent/scripts/install_script_agent7.sh)"

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
WORKDIR /app
ENV UV_SYSTEM_PYTHON=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_PROGRESS=1 \
    PYTHONUNBUFFERED=1 \
    DOCKER_CONTAINER=1

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates openssl supervisor \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ddsource /opt/datadog-agent/embedded/bin/trace-agent /opt/datadog-agent/embedded/bin/trace-agent
RUN mkdir -p /etc/datadog-agent /opt/datadog-agent/run

COPY agents/requirements.txt /app/requirements.txt
RUN uv pip install -r /app/requirements.txt

COPY agents/sidecar/supervisord.conf /etc/supervisor/conf.d/supervisord.conf
COPY agents/sidecar/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

COPY agents /app/agents

EXPOSE 9000
EXPOSE 8080
ENTRYPOINT ["/entrypoint.sh"]
