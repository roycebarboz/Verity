"""The specialist template: a Strands agent served over A2A for AgentCore Runtime.

A specialist module supplies a name, a description of what it answers, its skills and its
tools; everything else (model via LiteLLM, key, prompt version, machine token, Datadog) is
the same for every specialist and happens here at start-up.
"""

import logging
import os
from collections.abc import Callable

import boto3
import uvicorn
from a2a.types import AgentSkill
from fastapi import FastAPI
from strands import Agent
from strands.models.litellm import LiteLLMModel
from strands.multiagent.a2a import A2AServer

from agents.specialist import cost, grounding, observability, telemetry, tracecontext
from agents.specialist.config import SpecialistConfig, load_config
from agents.specialist.gateway import GatewayClient

logger = logging.getLogger(__name__)


def load_from_aws(agent: str) -> SpecialistConfig:
    region = boto3.session.Session().region_name or "us-east-1"
    return load_config(
        agent,
        ssm=boto3.client("ssm", region_name=region),
        secrets=boto3.client("secretsmanager", region_name=region),
        cognito=boto3.client("cognito-idp", region_name=region),
        control=boto3.client("bedrock-agentcore-control", region_name=region),
    )


def build_app(
    *,
    agent: str,
    display_name: str,
    description: str,
    skills: list[AgentSkill],
    make_tools: Callable[[GatewayClient], list],
    grounding_tools: frozenset[str] = frozenset(),
) -> FastAPI:
    config = load_from_aws(agent)
    # LiteLLM reads the provider key from the environment; it came from Secrets Manager.
    os.environ["OPENAI_API_KEY"] = config.openai_api_key

    hooks = []
    metrics = telemetry.from_env(agent)
    if metrics is not None:
        hooks.append(telemetry.MetricsHooks(metrics))
    llmobs = (
        os.environ.get("LLMOBS_ENABLED", "").lower() == "true" and observability.enable_llmobs()
    )
    if llmobs or metrics is not None:
        cost.install(observability.ML_APP, metrics)
    if llmobs:
        tags = {"agent": display_name, "prompt_version": config.prompt_version}
        hooks.append(
            observability.LLMObsAgentHooks(
                agent_name=display_name, prompt_version=config.prompt_version
            )
        )
        if grounding_tools:
            hooks.append(
                grounding.GroundingHooks(
                    source_tools=grounding_tools, ml_app=observability.ML_APP, tags=tags
                )
            )

    gateway = GatewayClient(
        url=config.gateway_url,
        token_endpoint=config.token_endpoint,
        scope=config.scope,
        client_id=config.client_id,
        client_secret=config.client_secret,
    )
    strands_agent = Agent(
        model=LiteLLMModel(model_id=config.model, params={"stream": False}),
        tools=make_tools(gateway),
        system_prompt=config.system_prompt,
        name=display_name,
        description=description,
        hooks=hooks,
    )
    logger.info(
        "%s ready: model=%s prompt=%s",
        display_name,
        config.model,
        config.prompt_version,
    )

    a2a = A2AServer(
        agent=strands_agent,
        http_url=os.environ.get("AGENTCORE_RUNTIME_URL", "http://127.0.0.1:9000/"),
        serve_at_root=True,
        skills=skills,
    )
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"status": "healthy"}

    app.mount("/", a2a.to_fastapi_app())
    return app


def serve(app: FastAPI) -> None:
    # Outside ddtrace's middleware, so the Harness's trace is visible when it extracts.
    uvicorn.run(
        tracecontext.with_traceparent(app),
        host=os.environ.get("AGENT_HOST", "127.0.0.1"),
        port=9000,
    )
