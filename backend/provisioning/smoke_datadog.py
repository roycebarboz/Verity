"""Check that a specialist's telemetry reaches Datadog: ask the Knowledge agent one question,
then wait for its APM span, its LLM Observability agent span and its invocation metric.

python -m provisioning.smoke_datadog

Needs l6_datadog_monitors (the application key) and a deployed Knowledge agent. A specialist
can answer normally while its trace-agent sidecar is down, so this is the check that the
sidecar works; the runtime logs also print "trace-agent ready" or "trace-agent NOT ready".
"""

import sys
import time

import boto3

from provisioning.common import region, ssm_client
from provisioning.l6_datadog_monitors import INVOCATIONS, _api
from provisioning.smoke_knowledge_agent import QUESTION, ask

SERVICE = "verity-knowledge-agent"
AGENT_SPAN = "Knowledge Agent"
WAIT_SECONDS = 180


def _apm_spans(api, since: str) -> int:
    body = {
        "data": {
            "type": "search_request",
            "attributes": {
                "filter": {
                    "query": f'service:{SERVICE} -resource_name:"GET /ping"',
                    "from": since,
                    "to": "now",
                },
                "page": {"limit": 1},
            },
        }
    }
    return len(api.request("POST", "/api/v2/spans/events/search", body).get("data", []))


def _llmobs_spans(api, since: str) -> int:
    body = {
        "data": {
            "type": "spans",
            "attributes": {
                "filter": {"query": "@ml_app:verity", "from": since, "to": "now"},
                "page": {"limit": 50},
            },
        }
    }
    spans = api.request("POST", "/api/v2/llm-obs/v1/spans/events/search", body).get("data", [])
    return sum(1 for s in spans if s.get("attributes", {}).get("name") == AGENT_SPAN)


def _metric_points(api, since: int) -> int:
    query = f"sum:{INVOCATIONS}{{agent:knowledge}}.as_count()"
    series = api.request("GET", f"/api/v1/query?from={since}&to={int(time.time())}&query={query}")
    return sum(len(s.get("pointlist", [])) for s in series.get("series", []))


def main() -> int:
    api = _api(ssm_client(), boto3.client("secretsmanager", region_name=region()))
    started = int(time.time())
    since = f"{started * 1000 - 60_000}"  # ms; a minute of slack for clock skew
    resp = ask(QUESTION)
    print("agent status:", resp.status_code)
    if resp.status_code != 200:
        return 1
    checks = {
        "APM span": lambda: _apm_spans(api, since),
        "LLM Observability agent span": lambda: _llmobs_spans(api, since),
        "invocation metric": lambda: _metric_points(api, started - 60),
    }
    found: set[str] = set()
    deadline = time.time() + WAIT_SECONDS
    while time.time() < deadline and len(found) < len(checks):
        for name, check in checks.items():
            if name not in found and check():
                found.add(name)
                print(f"  found {name}")
        if len(found) < len(checks):
            time.sleep(15)
    missing = [name for name in checks if name not in found]
    for name in missing:
        print(f"  MISSING {name} after {WAIT_SECONDS}s")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
