"""Layer 6 monitors and SLO: created idempotently, removed by teardown.

Only the Datadog API is faked (an in-memory store behind the same `request` call).
"""

import pytest
from provisioning import l6_datadog_monitors as dd


class FakeApi:
    def __init__(self):
        self.monitors: dict[int, dict] = {}
        self.slos: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self._ids = iter(range(1, 100))

    def request(self, method: str, path: str, body: dict | None = None):
        path = path.split("?")[0]  # filters are the real API's job; the fake returns all
        self.calls.append((method, path))
        if (method, path) == ("GET", "/api/v1/monitor"):
            return list(self.monitors.values())
        if (method, path) == ("POST", "/api/v1/monitor"):
            monitor = {**body, "id": next(self._ids)}
            self.monitors[monitor["id"]] = monitor
            return monitor
        if method == "PUT" and path.startswith("/api/v1/monitor/"):
            monitor_id = int(path.rsplit("/", 1)[1])
            self.monitors[monitor_id] = {**body, "id": monitor_id}
            return self.monitors[monitor_id]
        if method == "DELETE" and path.startswith("/api/v1/monitor/"):
            self.monitors.pop(int(path.rsplit("/", 1)[1]), None)
            return {}
        if (method, path) == ("GET", "/api/v1/slo"):
            return {"data": list(self.slos.values())}
        if (method, path) == ("POST", "/api/v1/slo"):
            slo = {**body, "id": f"slo{next(self._ids)}"}
            self.slos[slo["id"]] = slo
            return {"data": [slo]}
        if method == "PUT" and path.startswith("/api/v1/slo/"):
            slo_id = path.rsplit("/", 1)[1]
            self.slos[slo_id] = {**body, "id": slo_id}
            return {"data": [self.slos[slo_id]]}
        if method == "DELETE" and path.startswith("/api/v1/slo/"):
            self.slos.pop(path.rsplit("/", 1)[1], None)
            return {}
        raise AssertionError(f"unexpected call {method} {path}")


def run(api, action):
    dd.run_create(dd.steps(api)) if action == "up" else dd.run_teardown(dd.steps(api))


def test_latency_and_error_monitors_and_a_99_percent_7_day_slo_are_created():
    api = FakeApi()

    run(api, "up")

    names = {m["name"] for m in api.monitors.values()}
    assert names == {dd.LATENCY_MONITOR, dd.ERROR_MONITOR}
    (slo,) = api.slos.values()
    assert slo["type"] == "metric"
    assert slo["thresholds"] == [{"timeframe": "7d", "target": 99.0}]


def test_blocked_calls_are_not_errors_and_not_in_the_slo():
    api = FakeApi()
    run(api, "up")

    error = next(m for m in api.monitors.values() if m["name"] == dd.ERROR_MONITOR)
    assert "status:error" in error["query"]
    assert "!status:blocked" in error["query"]
    (slo,) = api.slos.values()
    assert "!status:blocked" in slo["query"]["denominator"]
    assert "status:ok" in slo["query"]["numerator"]


def test_running_up_twice_updates_in_place():
    api = FakeApi()
    run(api, "up")
    run(api, "up")

    assert len(api.monitors) == 2
    assert len(api.slos) == 1


def test_teardown_removes_everything_and_is_rerunnable():
    api = FakeApi()
    run(api, "up")

    run(api, "down")
    run(api, "down")

    assert api.monitors == {}
    assert api.slos == {}


def test_teardown_leaves_other_monitors_alone():
    api = FakeApi()
    api.monitors[99] = {"id": 99, "name": "someone else's"}
    run(api, "up")

    run(api, "down")

    assert list(api.monitors) == [99]


def test_monitors_alert_per_agent():
    api = FakeApi()
    run(api, "up")

    assert all("by {agent}" in m["query"] for m in api.monitors.values())


def test_missing_app_key_is_a_clear_error(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("DD_APP_KEY", raising=False)
    with pytest.raises(SystemExit, match="DD_APP_KEY"):
        dd.require_app_key(None)
