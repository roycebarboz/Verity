"""Layer 6: the latency and error-rate monitors and the availability SLO over the agents' metrics.

DD_API_KEY=... DD_APP_KEY=... python -m provisioning.l6_datadog_monitors up|down

Needs l6_datadog (the API key) and a Datadog application key, kept in Secrets Manager. Monitors
and the SLO are matched by name, so re-running updates them in place and teardown removes only
these. They read the custom metrics the specialists submit (`agents/specialist/telemetry.py`),
so they need no optional feature flag. Calls blocked by AI Guard are tagged `status:blocked`
and excluded from the error rate and the SLO.

Datadog documents no API for switching on managed evaluations, so that step is a manual one.
"""

import json
import os
import sys
import urllib.parse
import urllib.request

import boto3

from provisioning.common import Step, get_param, region, run_create, run_teardown, ssm_client
from provisioning.l2_inference import delete_secret, put_secret, secret_exists
from provisioning.l6_datadog import DD_SECRET, DEFAULT_SITE, site_param

DD_APP_SECRET = "verity/datadog_app_key"
LATENCY_MONITOR = "Verity agent latency high"
ERROR_MONITOR = "Verity agent error rate high"
SLO_NAME = "Verity agent availability"
LATENCY_THRESHOLD_MS = 30_000
ERROR_RATE_THRESHOLD = 0.05
TAGS = ["service:verity", "managed-by:provisioning"]

INVOCATIONS = "verity.agent.invocations"
NOT_BLOCKED = f"sum:{INVOCATIONS}{{!status:blocked}} by {{agent}}.as_count()"
SLO_TOTAL = f"sum:{INVOCATIONS}{{!status:blocked}}.as_count()"
SLO_GOOD = f"sum:{INVOCATIONS}{{status:ok}}.as_count()"
SLO_TARGET = 99.0


class DatadogApi:
    def __init__(self, site: str, api_key: str, app_key: str):
        self._base = f"https://api.{site}"
        self._headers = {
            "Content-Type": "application/json",
            "DD-API-KEY": api_key,
            "DD-APPLICATION-KEY": app_key,
        }

    def request(self, method: str, path: str, body: dict | None = None):
        request = urllib.request.Request(
            self._base + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers=self._headers,
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
        return json.loads(raw) if raw else {}


def monitor_definitions() -> list[dict]:
    return [
        {
            "name": LATENCY_MONITOR,
            "type": "metric alert",
            "query": (
                f"avg(last_15m):avg:verity.agent.latency_ms{{!status:blocked}} by {{agent}} "
                f"> {LATENCY_THRESHOLD_MS}"
            ),
            "message": (
                f"{{{{agent.name}}}} is slow: average reply time is over "
                f"{LATENCY_THRESHOLD_MS // 1000}s for 15 minutes."
            ),
            "tags": TAGS,
            "options": {"thresholds": {"critical": LATENCY_THRESHOLD_MS}, "notify_no_data": False},
        },
        {
            "name": ERROR_MONITOR,
            "type": "query alert",
            "query": (
                f"sum(last_15m):sum:{INVOCATIONS}{{status:error}} by {{agent}}.as_count() / "
                f"{NOT_BLOCKED} > {ERROR_RATE_THRESHOLD}"
            ),
            "message": (
                f"{{{{agent.name}}}} fails over {ERROR_RATE_THRESHOLD:.0%} of calls "
                "(AI Guard blocks excluded)."
            ),
            "tags": TAGS,
            "options": {
                "thresholds": {"critical": ERROR_RATE_THRESHOLD},
                "notify_no_data": False,
            },
        },
    ]


def slo_definition() -> dict:
    return {
        "name": SLO_NAME,
        "type": "metric",
        "description": "Share of agent calls that succeed, not counting calls AI Guard blocked.",
        "query": {"numerator": SLO_GOOD, "denominator": SLO_TOTAL},
        "thresholds": [{"timeframe": "7d", "target": SLO_TARGET}],
        "tags": TAGS,
    }


def _monitor_id(api, name: str) -> int | None:
    query = urllib.parse.urlencode({"name": name})
    for monitor in api.request("GET", f"/api/v1/monitor?{query}") or []:
        if monitor["name"] == name:
            return monitor["id"]
    return None


def _slo_id(api, name: str) -> str | None:
    query = urllib.parse.urlencode({"query": name})
    for slo in api.request("GET", f"/api/v1/slo?{query}").get("data", []):
        if slo["name"] == name:
            return slo["id"]
    return None


def _upsert_monitor(api, definition: dict) -> None:
    existing = _monitor_id(api, definition["name"])
    if existing is None:
        api.request("POST", "/api/v1/monitor", definition)
    else:
        api.request("PUT", f"/api/v1/monitor/{existing}", definition)


def _delete_monitor(api, name: str) -> None:
    existing = _monitor_id(api, name)
    if existing is not None:
        api.request("DELETE", f"/api/v1/monitor/{existing}")


def _upsert_slo(api, definition: dict) -> None:
    existing = _slo_id(api, definition["name"])
    if existing is None:
        api.request("POST", "/api/v1/slo", definition)
    else:
        api.request("PUT", f"/api/v1/slo/{existing}", definition)


def _delete_slo(api, name: str) -> None:
    existing = _slo_id(api, name)
    if existing is not None:
        api.request("DELETE", f"/api/v1/slo/{existing}")


def _managed_evaluations_note() -> None:
    print(
        "  managed evaluations have no documented API: in Datadog open AI Observability > "
        "Evaluators > Create Evaluator, pick each managed evaluator for ml_app 'verity' and "
        "Save and Publish. The grounding judge needs no setup; the agents submit it themselves."
    )


def steps(api) -> list[Step]:
    steps = [
        Step(
            f"monitor {d['name']}",
            lambda d=d: _upsert_monitor(api, d),
            lambda d=d: _delete_monitor(api, d["name"]),
        )
        for d in monitor_definitions()
    ]
    steps.append(
        Step(
            f"SLO {SLO_NAME}",
            lambda: _upsert_slo(api, slo_definition()),
            lambda: _delete_slo(api, SLO_NAME),
        )
    )
    steps.append(Step("managed evaluations (manual)", _managed_evaluations_note, lambda: None))
    return steps


def require_app_key(secrets) -> str:
    key = os.environ.get("DD_APP_KEY")
    if key:
        put_secret(secrets, DD_APP_SECRET, key)
        return key
    if secrets is not None and secret_exists(secrets, DD_APP_SECRET):
        return secrets.get_secret_value(SecretId=DD_APP_SECRET)["SecretString"]
    sys.exit("set DD_APP_KEY to create Datadog monitors and the SLO")


def _api(ssm, secrets) -> DatadogApi:
    api_key = secrets.get_secret_value(SecretId=DD_SECRET)["SecretString"]
    site = get_param(ssm, site_param(), default=DEFAULT_SITE)
    return DatadogApi(site, api_key, require_app_key(secrets))


def up(ssm=None, secrets=None) -> None:
    ssm = ssm or ssm_client()
    secrets = secrets or boto3.client("secretsmanager", region_name=region())
    run_create(steps(_api(ssm, secrets)))


def down(ssm=None, secrets=None) -> None:
    ssm = ssm or ssm_client()
    secrets = secrets or boto3.client("secretsmanager", region_name=region())
    run_teardown(steps(_api(ssm, secrets)))
    delete_secret(secrets, DD_APP_SECRET)


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.l6_datadog_monitors up|down")
    {"up": up, "down": down}[action]()
