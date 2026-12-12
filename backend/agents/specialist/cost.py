"""Per-call cost from LiteLLM, attached to the agent's model spans (ADR 0002).

Datadog's own litellm integration is switched off (DD_TRACE_LITELLM_ENABLED=false in the
entrypoint) and this module opens the model span instead, so LiteLLM's priced cost lands on the
span itself next to the token counts. Chat calls are made non-streaming for the same reason: a
whole response is priced in one go.
"""

import functools
import logging

import litellm

from agents.specialist.telemetry import MetricsClient

logger = logging.getLogger(__name__)


def cost_metrics(response) -> dict[str, float]:
    """Token counts and USD cost of one chat response, in Datadog LLM Observability's names."""
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "prompt_tokens", 0) or 0
    output_tokens = getattr(usage, "completion_tokens", 0) or 0
    metrics: dict[str, float] = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
    }
    try:
        prompt_cost, completion_cost = litellm.cost_per_token(
            model=response.model,
            prompt_tokens=input_tokens,
            completion_tokens=output_tokens,
        )
    except Exception as exc:  # model missing from LiteLLM's price map: keep the span, drop the cost
        logger.warning("LLM cost unavailable, span carries tokens only: %s", exc)
        return metrics
    metrics.update(
        input_cost=prompt_cost,
        output_cost=completion_cost,
        total_cost=prompt_cost + completion_cost,
    )
    return metrics


def install(ml_app: str, metrics: MetricsClient | None = None) -> None:
    """Make every `litellm.acompletion` open a Datadog model span carrying its cost.

    With `metrics`, the cost is also submitted as a per-agent custom metric."""
    from ddtrace.llmobs import LLMObs

    original = litellm.acompletion
    if getattr(original, "_verity_costed", False):
        return

    @functools.wraps(original)
    async def acompletion(*args, **kwargs):
        model = kwargs.get("model") or (args[0] if args else "")
        if not LLMObs.enabled:
            response = await original(*args, **kwargs)
            if metrics is not None:
                metrics.cost(cost_metrics(response), model=model)
            return response
        try:
            provider = litellm.get_llm_provider(model)[1]
        except Exception:  # unknown to LiteLLM: the span still carries tokens and cost
            provider = "unknown"
        with LLMObs.llm(model_name=model, model_provider=provider, ml_app=ml_app) as span:
            response = await original(*args, **kwargs)
            try:
                priced = cost_metrics(response)
                if metrics is not None:
                    metrics.cost(priced, model=model)
                LLMObs.annotate(
                    span=span,
                    input_data=kwargs.get("messages"),
                    output_data=[
                        {
                            "role": "assistant",
                            "content": response.choices[0].message.content or "",
                        }
                    ],
                    metrics=priced,
                )
            except Exception as exc:  # telemetry must never break the agent
                logger.warning("could not annotate model span: %s", exc)
            return response

    acompletion._verity_costed = True
    litellm.acompletion = acompletion
