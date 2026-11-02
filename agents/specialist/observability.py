"""Datadog LLM Observability for a specialist: an `agent` span per invocation with its model
spans (see cost.py) and `tool` spans nested under it.

Spans ride the in-container trace-agent sidecar, never agentless: agentless would also divert
ordinary APM spans (including AI Guard's) off the sidecar. Everything here is best-effort, so
an observability failure never breaks the agent.
"""

import json
import logging
import os

from agents.specialist.telemetry import BLOCKED_KEY, SPAN_CONTEXT_KEY

logger = logging.getLogger(__name__)

ML_APP = os.environ.get("DD_LLMOBS_ML_APP", "verity")
_AGENT_SPAN = "_llmobs_agent_span"
_TOOL_SPAN = "_llmobs_tool_span:"  # + toolUseId


def enable_llmobs() -> bool:
    try:
        from ddtrace.llmobs import LLMObs
    except Exception as exc:
        logger.warning("LLMObs unavailable, Agent Observability disabled: %s", exc)
        return False
    if LLMObs.enabled:
        return True
    try:
        LLMObs.enable(ml_app=ML_APP, integrations_enabled=True, agentless_enabled=False)
        return True
    except Exception as exc:
        logger.warning("LLMObs.enable failed, Agent Observability disabled: %s", exc)
        return False


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content or [] if isinstance(b, dict) and "text" in b)


class LLMObsAgentHooks:
    """Strands HookProvider opening and closing the agent and tool spans."""

    def __init__(self, *, agent_name: str, prompt_version: str):
        from ddtrace.llmobs import LLMObs

        self._llmobs = LLMObs
        self._name = agent_name
        self._tags = {"agent": agent_name, "prompt_version": prompt_version}

    def register_hooks(self, registry, **kwargs) -> None:
        from strands.hooks.events import (
            AfterInvocationEvent,
            AfterToolCallEvent,
            BeforeInvocationEvent,
            BeforeToolCallEvent,
        )

        registry.add_callback(BeforeInvocationEvent, self._before_invocation)
        registry.add_callback(AfterInvocationEvent, self._after_invocation)
        registry.add_callback(BeforeToolCallEvent, self._before_tool)
        registry.add_callback(AfterToolCallEvent, self._after_tool)

    def _before_invocation(self, event) -> None:
        try:
            span = self._llmobs._instance._start_span("agent", name=self._name, ml_app=ML_APP)
            event.invocation_state[_AGENT_SPAN] = span
            event.invocation_state[SPAN_CONTEXT_KEY] = self._llmobs.export_span(span=span)
            messages = getattr(event, "messages", None) or event.agent.messages
            user = next((m for m in reversed(messages or []) if m.get("role") == "user"), None)
            self._llmobs.annotate(
                span=span,
                input_data=_text(user and user.get("content")),
                tags=self._tags,
            )
        except Exception as exc:
            logger.warning("LLMObs before_invocation failed: %s", exc)

    def _after_invocation(self, event) -> None:
        span = event.invocation_state.pop(_AGENT_SPAN, None)
        if span is None:
            return
        try:
            message = getattr(getattr(event, "result", None), "message", None) or {}
            self._llmobs.annotate(span=span, output_data=_text(message.get("content")))
            if event.invocation_state.get(BLOCKED_KEY):  # a verdict, not a quality failure
                self._llmobs.annotate(span=span, tags={"outcome": "blocked"})
        except Exception as exc:
            logger.warning("LLMObs after_invocation failed: %s", exc)
        finally:
            span.finish()

    def _before_tool(self, event) -> None:
        try:
            use = event.tool_use
            span = self._llmobs._instance._start_span("tool", name=use["name"], ml_app=ML_APP)
            self._llmobs.annotate(span=span, input_data=json.dumps(use.get("input", {})))
            event.invocation_state[_TOOL_SPAN + use.get("toolUseId", "")] = span
        except Exception as exc:
            logger.warning("LLMObs before_tool failed: %s", exc)

    def _after_tool(self, event) -> None:
        span = event.invocation_state.pop(_TOOL_SPAN + event.tool_use.get("toolUseId", ""), None)
        if span is None:
            return
        try:
            result = event.result or {}
            out = "\n".join(
                c["text"] if "text" in c else json.dumps(c.get("json"), default=str)
                for c in result.get("content", [])
            )
            self._llmobs.annotate(span=span, output_data=out)
        except Exception as exc:
            logger.warning("LLMObs after_tool failed: %s", exc)
        finally:
            span.finish()
