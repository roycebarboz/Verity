"""Invoke the deployed Knowledge agent directly with a CloudOps question.

python -m provisioning.smoke_knowledge_agent ["question"]

Passes when the agent answers and names at least one source document (a `.md` file).
"""

import json
import re
import sys
import uuid

from provisioning.common import get_param, param_name, region, ssm_client
from provisioning.l3_knowledge_agent import runtime_url, signed_request

QUESTION = "How do I rotate an API key?"


def answer_text(payload: dict) -> str:
    result = payload.get("result", {})
    return "\n".join(
        part["text"]
        for artifact in result.get("artifacts", [])
        for part in artifact.get("parts", [])
        if part.get("kind") == "text"
    )


def ask(question: str):
    arn = get_param(ssm_client(), param_name("l3", "knowledge_runtime_arn"))
    if arn is None:
        sys.exit("the Knowledge agent isn't deployed (run provisioning.l3_knowledge_agent up)")
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "message/send",
            "params": {
                "message": {
                    "role": "user",
                    "parts": [{"kind": "text", "text": question}],
                    "messageId": str(uuid.uuid4()),
                }
            },
        }
    )
    return signed_request("POST", runtime_url(arn, region()), region(), body)


def main() -> int:
    resp = ask(sys.argv[1] if len(sys.argv) > 1 else QUESTION)
    print("status:", resp.status_code)
    if resp.status_code != 200:
        print(resp.text[:500])
        return 1
    text = answer_text(resp.json())
    print(text)
    sources = set(re.findall(r"[\w\-]+\.md", text))
    print("sources named:", sorted(sources))
    return 0 if text and sources else 1


if __name__ == "__main__":
    sys.exit(main())
