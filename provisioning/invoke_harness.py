"""Invoke the deployed Harness as a Customer and stream the answer.

python -m provisioning.invoke_harness [--actor ID] [--session ID] ["question"]

`--actor` is the Customer (scopes long-term Memory); `--session` is the Conversation. Reuse the
same actor with a new session to see Memory carry across Conversations. Passes when the answer
names at least one source document (a `.md` file).
"""

import argparse
import re
import sys
import uuid
from collections.abc import Iterable, Iterator

import boto3
from botocore.config import Config

from provisioning.common import get_param, param_name, region, ssm_client

QUESTION = "How do I rotate an API key?"


def stream_text(events: Iterable[dict]) -> Iterator[str]:
    """The text deltas of a Harness response stream; stream errors raise."""
    for event in events:
        for kind in ("validationException", "internalServerException", "runtimeClientError"):
            if kind in event:
                raise RuntimeError(f"{kind}: {event[kind]}")
        delta = event.get("contentBlockDelta", {}).get("delta", {})
        if "text" in delta:
            yield delta["text"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("question", nargs="?", default=QUESTION)
    parser.add_argument("--actor", default="cust-demo-1")
    parser.add_argument("--session", default=str(uuid.uuid4()))
    args = parser.parse_args()

    arn = get_param(ssm_client(), param_name("l3", "harness_arn"))
    if arn is None:
        sys.exit("the Harness isn't deployed (run provisioning.l3_harness up)")
    client = boto3.client(
        "bedrock-agentcore", region_name=region(), config=Config(read_timeout=300)
    )
    print(f"actor: {args.actor}  session: {args.session}\n")
    response = client.invoke_harness(
        harnessArn=arn,
        runtimeSessionId=args.session,  # a UUID is long enough (the API needs >= 33 chars)
        actorId=args.actor,
        messages=[{"role": "user", "content": [{"text": args.question}]}],
    )
    answer = ""
    for chunk in stream_text(response["stream"]):
        print(chunk, end="", flush=True)
        answer += chunk
    print()
    sources = set(re.findall(r"[\w\-]+\.md", answer))
    print("sources named:", sorted(sources))
    return 0 if answer and sources else 1


if __name__ == "__main__":
    sys.exit(main())
