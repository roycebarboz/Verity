"""KB tool Lambda behind the Tool gateway: `search_kb(query)`.

The Gateway passes the tool arguments as the event and names the tool in the client context.
"""

import os
from functools import cache
from posixpath import basename

import boto3

TOP_K = 5


@cache
def _bedrock():
    return boto3.client("bedrock-agent-runtime")


def _tool_name(context) -> str:
    # The Gateway prefixes the tool with its target name: `<target>___<tool>`.
    return context.client_context.custom["bedrockAgentCoreToolName"].split("___")[-1]


def search_kb(query: str) -> dict:
    response = _bedrock().retrieve(
        knowledgeBaseId=os.environ["KB_ID"],
        retrievalQuery={"text": query},
        retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": TOP_K}},
    )
    return {
        "results": [
            {
                "text": r["content"]["text"],
                "source": basename(r["location"]["s3Location"]["uri"]),
                "score": r["score"],
            }
            for r in response["retrievalResults"]
        ]
    }


def lambda_handler(event, context):
    tool = _tool_name(context)
    if tool != "search_kb":
        return {"error": f"unknown tool: {tool}"}
    query = (event.get("query") or "").strip()
    if not query:
        return {"error": "query is required"}
    return search_kb(query)
