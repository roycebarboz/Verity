"""Grounding judge: is a reply supported by the knowledge-base content the agent used?

After an agent answers, the passages its knowledge tools returned are compared with the reply by
a judge model, and the score is submitted to Datadog as an evaluation on the agent span. Blocked
invocations are never judged (an AI Guard block is not a quality failure), and neither are
replies from calls that read no knowledge-base content. Judging runs off the request path.
"""

import json
import logging
import os
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass

from agents.specialist.observability import _text
from agents.specialist.telemetry import BLOCKED_KEY, SPAN_CONTEXT_KEY

logger = logging.getLogger(__name__)

LABEL = "grounding"
PASS_AT = 0.8
JUDGE_MODEL_ENV = "GROUNDING_JUDGE_MODEL"
DEFAULT_JUDGE_MODEL = "gpt-4.1-mini"
_CONTEXT_KEY = "_verity_grounding_context"

PROMPT = """You check whether a support reply is supported by the knowledge-base passages the \
assistant read.

Question:
{question}

Knowledge-base passages:
{context}

Reply:
{answer}

Score from 0 to 1: 1 means every factual claim in the reply is supported by the passages, 0 means \
none is. Claims the passages do not support, or contradict, lower the score. Answer with JSON \
only: {{"score": <number>, "unsupported": [<claims>], "reasoning": "<one sentence>"}}"""


@dataclass(frozen=True)
class Verdict:
    score: float
    reasoning: str = ""

    @property
    def assessment(self) -> str:
        return "pass" if self.score >= PASS_AT else "fail"


def parse_verdict(raw: str) -> Verdict | None:
    text = re.sub(r"^```(?:json)?|```$", "", (raw or "").strip(), flags=re.M).strip()
    try:
        data = json.loads(text)
        score = data["score"]
    except (ValueError, KeyError, TypeError):
        return None
    if isinstance(score, bool) or not isinstance(score, int | float) or not 0 <= score <= 1:
        return None
    unsupported = data.get("unsupported") or []
    reasoning = str(data.get("reasoning") or "")
    if unsupported:
        reasoning = f"{reasoning} Unsupported: {'; '.join(map(str, unsupported))}".strip()
    return Verdict(score=float(score), reasoning=reasoning)


def judge_grounding(
    *, question: str, context: list[str], answer: str, complete: Callable[[str], str]
) -> Verdict | None:
    if not context:
        return None
    prompt = PROMPT.format(question=question, context="\n---\n".join(context), answer=answer)
    return parse_verdict(complete(prompt))


def litellm_complete(prompt: str) -> str:
    import litellm

    response = litellm.completion(
        model=os.environ.get(JUDGE_MODEL_ENV, DEFAULT_JUDGE_MODEL),
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    return response.choices[0].message.content or ""


class GroundingHooks:
    """Strands HookProvider collecting what the knowledge tools returned and judging the reply."""

    def __init__(self, *, source_tools: frozenset[str], ml_app: str, tags: dict[str, str]):
        from ddtrace.llmobs import LLMObs

        self._llmobs = LLMObs
        self._source_tools = source_tools
        self._ml_app = ml_app
        self._tags = tags

    def register_hooks(self, registry, **kwargs) -> None:
        from strands.hooks.events import AfterInvocationEvent, AfterToolCallEvent

        registry.add_callback(AfterToolCallEvent, self._collect)
        registry.add_callback(AfterInvocationEvent, self._judge)

    def _collect(self, event) -> None:
        if event.tool_use["name"] not in self._source_tools:
            return
        content = (event.result or {}).get("content", [])
        passages = [
            c["text"] if "text" in c else json.dumps(c.get("json"), default=str) for c in content
        ]
        event.invocation_state.setdefault(_CONTEXT_KEY, []).extend(passages)

    def _judge(self, event) -> None:
        state = event.invocation_state
        context = state.pop(_CONTEXT_KEY, [])
        if state.get(BLOCKED_KEY) or not context:
            return
        try:
            messages = getattr(event, "messages", None) or event.agent.messages
            user = next((m for m in reversed(messages or []) if m.get("role") == "user"), None)
            question = _text(user and user.get("content"))
            answer = _text((getattr(event.result, "message", None) or {}).get("content"))
            span = state.get(SPAN_CONTEXT_KEY)
            if span is None:
                logger.warning("grounding judge skipped: no agent span")
                return
        except Exception as exc:
            logger.warning("grounding judge skipped: %s", exc)
            return
        threading.Thread(
            target=self._score, args=(span, question, context, answer), daemon=True
        ).start()

    def _score(self, span, question: str, context: list[str], answer: str) -> None:
        try:
            verdict = judge_grounding(
                question=question,
                context=context,
                answer=answer,
                complete=litellm_complete,
            )
            if verdict is None:
                return
            self._llmobs.submit_evaluation(
                span=span,
                ml_app=self._ml_app,
                label=LABEL,
                metric_type="score",
                value=verdict.score,
                tags=self._tags,
                assessment=verdict.assessment,
                reasoning=verdict.reasoning,
            )
        except Exception as exc:
            logger.warning("grounding evaluation failed: %s", exc)
