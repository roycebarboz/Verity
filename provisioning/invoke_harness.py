"""Invoke the deployed Harness as a Customer and stream the answer.

python -m provisioning.invoke_harness [--actor ID] [--session ID] [--customer ID] ["question"]

`--actor` is the Customer (scopes long-term Memory); `--session` is the Conversation. Reuse the
same actor with a new session to see Memory carry across Conversations. Passes when the answer
names at least one source document (a `.md` file).

`--customer` (a seeded Customer ID) stands in for the Chat API: it signs an identity assertion
for that Customer, sends it as baggage (never in the message) and sets the actor, then passes
when the answer names that Customer's plan and no other plan.
"""

import argparse
import base64
import hashlib
import hmac
import json
import re
import sys
import time
import uuid
from collections.abc import Iterable, Iterator

import boto3
from botocore.config import Config

from provisioning.common import get_param, param_name, region, ssm_client
from provisioning.customers import IDENTITY_KEY_SECRET, SEED_CUSTOMERS

QUESTION = "How do I rotate an API key?"


def stream_text(events: Iterable[dict]) -> Iterator[str]:
    """The text deltas of a Harness response stream; stream errors raise."""
    for event in events:
        for kind in (
            "validationException",
            "internalServerException",
            "runtimeClientError",
        ):
            if kind in event:
                raise RuntimeError(f"{kind}: {event[kind]}")
        delta = event.get("contentBlockDelta", {}).get("delta", {})
        if "text" in delta:
            yield delta["text"]


def sign_assertion(customer_id: str, conversation_id: str, key: str) -> str:
    """The same assertion the Chat API issues (see chat_api/chat.mjs)."""

    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    now = int(time.time())
    claims = {"sub": customer_id, "cid": conversation_id, "iat": now, "exp": now + 600}
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    signing_input = f"{head}.{b64(json.dumps(claims).encode())}"
    sig = hmac.new(key.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{b64(sig)}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("question", nargs="?", default=QUESTION)
    parser.add_argument("--actor", default="cust-demo-1")
    parser.add_argument("--session", default=str(uuid.uuid4()))
    parser.add_argument("--customer", choices=[c.customer_id for c in SEED_CUSTOMERS])
    args = parser.parse_args()
    baggage = {}
    if args.customer:
        args.actor = args.customer
        key = boto3.client("secretsmanager", region_name=region()).get_secret_value(
            SecretId=IDENTITY_KEY_SECRET
        )["SecretString"]
        assertion = sign_assertion(args.customer, args.session, key)
        baggage = {"baggage": f"identity={assertion}"}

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
        **baggage,
    )
    answer = ""
    for chunk in stream_text(response["stream"]):
        print(chunk, end="", flush=True)
        answer += chunk
    print()
    if args.customer:
        own = next(c.plan for c in SEED_CUSTOMERS if c.customer_id == args.customer)
        others = {c.plan for c in SEED_CUSTOMERS} - {own}
        print(
            "plan named:",
            own in answer,
            " other plans named:",
            any(o in answer for o in others),
        )
        return 0 if own in answer and not any(o in answer for o in others) else 1
    sources = set(re.findall(r"[\w\-]+\.md", answer))
    print("sources named:", sorted(sources))
    return 0 if answer and sources else 1


if __name__ == "__main__":
    sys.exit(main())
