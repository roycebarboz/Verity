"""Per-agent cost and latency metrics, and the grounding judge.

Only the Datadog intake (a recording `send`) and the judge model (a fake `complete`) are faked.
"""

import json

import pytest
from agents.specialist import cost
from agents.specialist.grounding import Verdict, judge_grounding, parse_verdict
from agents.specialist.telemetry import BLOCKED_KEY, MetricsClient, invocation_status


class Recorder:
    def __init__(self):
        self.sent: list[tuple[str, dict]] = []

    def __call__(self, url: str, body: dict) -> None:
        self.sent.append((url, body))

    @property
    def series(self) -> list[dict]:
        return [s for _, body in self.sent for s in body["series"]]


def client(rec: Recorder) -> MetricsClient:
    return MetricsClient(
        site="us5.datadoghq.com", agent="refund", env="dev", send=rec, now=lambda: 1000
    )


def test_cost_is_a_count_tagged_with_the_agent():
    rec = Recorder()

    client(rec).cost({"total_cost": 0.002, "input_tokens": 10, "output_tokens": 5}, model="m")

    assert rec.sent[0][0] == "https://api.us5.datadoghq.com/api/v2/series"
    by_name = {s["metric"]: s for s in rec.series}
    assert by_name["verity.agent.cost_usd"]["points"] == [{"timestamp": 1000, "value": 0.002}]
    assert by_name["verity.agent.cost_usd"]["type"] == 1  # count
    assert by_name["verity.agent.tokens"]["points"][0]["value"] == 15
    assert {"agent:refund", "env:dev", "model:m"} <= set(by_name["verity.agent.cost_usd"]["tags"])


def test_a_response_without_a_price_submits_tokens_only():
    rec = Recorder()

    client(rec).cost({"input_tokens": 3, "output_tokens": 1}, model="m")

    assert [s["metric"] for s in rec.series] == ["verity.agent.tokens"]


def test_an_invocation_submits_latency_and_one_counted_status():
    rec = Recorder()

    client(rec).invocation(latency_ms=1234.5, status="ok")

    by_name = {s["metric"]: s for s in rec.series}
    assert by_name["verity.agent.latency_ms"]["type"] == 3  # gauge
    assert by_name["verity.agent.latency_ms"]["points"][0]["value"] == 1234.5
    assert by_name["verity.agent.invocations"]["points"][0]["value"] == 1
    assert "status:ok" in by_name["verity.agent.invocations"]["tags"]


def test_a_telemetry_failure_never_reaches_the_agent():
    def boom(url, body):
        raise OSError("intake down")

    MetricsClient(site="s", agent="a", env="e", send=boom).invocation(latency_ms=1, status="ok")


def test_status_separates_blocked_from_errors():
    assert invocation_status(failed=False, state={}) == "ok"
    assert invocation_status(failed=True, state={}) == "error"
    assert invocation_status(failed=False, state={BLOCKED_KEY: True}) == "blocked"
    # a block ends the call early; it is a verdict, not a failure
    assert invocation_status(failed=True, state={BLOCKED_KEY: True}) == "blocked"


def test_cost_metrics_come_from_litellm_pricing():
    class Usage:
        prompt_tokens = 1000
        completion_tokens = 100

    class Response:
        model = "gpt-4.1-mini"
        usage = Usage()

    metrics = cost.cost_metrics(Response())

    assert metrics["total_tokens"] == 1100
    assert metrics["total_cost"] > 0


# ---- grounding judge -------------------------------------------------------------------------


def completing(text: str):
    prompts: list[str] = []

    def complete(prompt: str) -> str:
        prompts.append(prompt)
        return text

    complete.prompts = prompts  # type: ignore[attr-defined]
    return complete


def test_the_judge_scores_a_reply_against_the_content_it_used():
    complete = completing(json.dumps({"score": 1.0, "unsupported": [], "reasoning": "all cited"}))

    verdict = judge_grounding(
        question="How do I rotate a key?",
        context=["Rotate keys under Settings (faq_api_key_rotation.md)"],
        answer="Rotate keys under Settings.",
        complete=complete,
    )

    assert verdict == Verdict(score=1.0, reasoning="all cited")
    assert "Rotate keys under Settings (faq_api_key_rotation.md)" in complete.prompts[0]
    assert "Rotate keys under Settings." in complete.prompts[0]


def test_an_unsupported_claim_lowers_the_verdict_to_a_fail():
    verdict = parse_verdict('{"score": 0.25, "unsupported": ["keys never expire"]}')

    assert verdict.score == 0.25
    assert verdict.assessment == "fail"
    assert "keys never expire" in verdict.reasoning


def test_a_reply_with_no_knowledge_base_content_is_not_judged():
    complete = completing("{}")

    assert judge_grounding(question="q", context=[], answer="a", complete=complete) is None
    assert complete.prompts == []


@pytest.mark.parametrize("raw", ["not json", '{"score": "high"}', '{"score": 7}', ""])
def test_an_unreadable_verdict_is_dropped_not_guessed(raw):
    assert parse_verdict(raw) is None


def test_json_wrapped_in_a_fence_still_parses():
    assert parse_verdict('```json\n{"score": 0.9}\n```').score == 0.9
