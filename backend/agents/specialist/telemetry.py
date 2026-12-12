"""Per-agent custom metrics for Datadog: cost, tokens, latency and invocation outcomes.

Submitted straight to the metrics intake with the API key the sidecar already holds, so they
don't depend on LLM Observability or on any optional feature flag. Everything is best-effort: a
failed submission is logged and dropped, never raised into the agent.

An invocation's `status` is `ok`, `error` or `blocked`. The AI Guard hook marks a block by
setting `invocation_state[BLOCKED_KEY]`; blocked calls are counted on their own so the error
monitor and the SLO, which exclude them, never read an attack that was stopped as a failure.
"""

import json
import logging
import os
import threading
import time
import urllib.request
from collections.abc import Callable

logger = logging.getLogger(__name__)

BLOCKED_KEY = "verity_blocked"
SPAN_CONTEXT_KEY = "_llmobs_agent_span_context"  # the agent span, for evaluations
_COUNT, _GAUGE = 1, 3


def invocation_status(*, failed: bool, state: dict) -> str:
    if state.get(BLOCKED_KEY):
        return "blocked"
    return "error" if failed else "ok"


def _post(url: str, body: dict, api_key: str) -> None:
    def run() -> None:
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "DD-API-KEY": api_key},
        )
        try:
            urllib.request.urlopen(request, timeout=5).close()
        except Exception as exc:
            logger.warning("metric submission failed: %s", exc)

    threading.Thread(target=run, daemon=True).start()


class MetricsClient:
    def __init__(
        self,
        *,
        site: str,
        agent: str,
        env: str,
        send: Callable[[str, dict], None],
        now: Callable[[], float] = time.time,
    ):
        self._url = f"https://api.{site}/api/v2/series"
        self._tags = [f"agent:{agent}", f"env:{env}"]
        self._send = send
        self._now = now

    def _series(self, metric: str, kind: int, value: float, extra: list[str]) -> dict:
        return {
            "metric": metric,
            "type": kind,
            "points": [{"timestamp": int(self._now()), "value": value}],
            "tags": [*self._tags, *extra],
        }

    def _flush(self, series: list[dict]) -> None:
        try:
            self._send(self._url, {"series": series})
        except Exception as exc:  # telemetry must never break the agent
            logger.warning("metric submission failed: %s", exc)

    def cost(self, metrics: dict[str, float], *, model: str) -> None:
        tags = [f"model:{model}"]
        series = []
        if "total_cost" in metrics:
            series.append(
                self._series("verity.agent.cost_usd", _COUNT, metrics["total_cost"], tags)
            )
        series.append(
            self._series(
                "verity.agent.tokens",
                _COUNT,
                metrics.get("input_tokens", 0) + metrics.get("output_tokens", 0),
                tags,
            )
        )
        self._flush(series)

    def invocation(self, *, latency_ms: float, status: str) -> None:
        self._flush(
            [
                self._series("verity.agent.latency_ms", _GAUGE, latency_ms, [f"status:{status}"]),
                self._series("verity.agent.invocations", _COUNT, 1, [f"status:{status}"]),
            ]
        )


def from_env(agent: str) -> MetricsClient | None:
    """A client when the sidecar's Datadog key is present, else None (metrics are skipped)."""
    api_key = os.environ.get("DD_API_KEY")
    if not api_key:
        return None
    return MetricsClient(
        site=os.environ.get("DD_SITE", "us5.datadoghq.com"),
        agent=agent,
        env=os.environ.get("DD_ENV", "dev"),
        send=lambda url, body: _post(url, body, api_key),
    )


class MetricsHooks:
    """Strands HookProvider timing each invocation and counting its outcome."""

    def __init__(self, metrics: MetricsClient):
        self._metrics = metrics

    def register_hooks(self, registry, **kwargs) -> None:
        from strands.hooks.events import AfterInvocationEvent, BeforeInvocationEvent

        registry.add_callback(BeforeInvocationEvent, self._before)
        registry.add_callback(AfterInvocationEvent, self._after)

    def _before(self, event) -> None:
        event.invocation_state["_verity_started"] = time.monotonic()

    def _after(self, event) -> None:
        started = event.invocation_state.pop("_verity_started", None)
        if started is None:
            return
        failed = getattr(event, "result", None) is None
        self._metrics.invocation(
            latency_ms=(time.monotonic() - started) * 1000,
            status=invocation_status(failed=failed, state=event.invocation_state),
        )
