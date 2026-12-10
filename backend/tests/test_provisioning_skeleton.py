"""Provisioning skeleton: SSM prefix, feature flags and idempotent create/teardown steps.

Runs against moto, so no AWS credentials or network access are needed.
"""

import boto3
import pytest
from moto import mock_aws
from provisioning import bootstrap
from provisioning.common import (
    DEFAULT_REGION,
    FLAGS,
    SSM_PREFIX,
    Step,
    delete_param,
    flag_enabled,
    get_param,
    param_name,
    put_param,
    region,
    run_create,
    run_teardown,
)


@pytest.fixture
def ssm(monkeypatch: pytest.MonkeyPatch):
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(key, "testing")
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    with mock_aws():
        yield boto3.client("ssm", region_name=DEFAULT_REGION)


def test_region_defaults_to_us_east_1(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    assert region() == "us-east-1"


def test_param_names_live_under_one_prefix():
    assert SSM_PREFIX == "/verity"
    assert param_name("flags", "ai_guard") == "/verity/flags/ai_guard"


def test_put_param_is_idempotent(ssm):
    name = param_name("l1", "kb_id")
    put_param(ssm, name, "abc")
    put_param(ssm, name, "abc")
    assert get_param(ssm, name) == "abc"


def test_get_param_returns_default_when_missing(ssm):
    assert get_param(ssm, param_name("nope"), default="x") == "x"


def test_delete_param_tolerates_missing(ssm):
    delete_param(ssm, param_name("nope"))


def test_flags_default_to_off(ssm):
    assert set(FLAGS) == {"ai_guard", "otlp_traces", "experiments"}
    assert not any(flag_enabled(ssm, f) for f in FLAGS)


def test_flag_reads_from_ssm(ssm):
    put_param(ssm, param_name("flags", "ai_guard"), "true")
    assert flag_enabled(ssm, "ai_guard")
    assert not flag_enabled(ssm, "experiments")


def test_unknown_flag_is_rejected(ssm):
    with pytest.raises(KeyError):
        flag_enabled(ssm, "bogus")


def test_steps_run_in_order_on_create_and_reverse_on_teardown():
    calls: list[str] = []
    steps = [
        Step("a", lambda: calls.append("up a"), lambda: calls.append("down a")),
        Step("b", lambda: calls.append("up b"), lambda: calls.append("down b")),
    ]
    run_create(steps)
    run_teardown(steps)
    assert calls == ["up a", "up b", "down b", "down a"]


def test_teardown_still_removes_earlier_steps_when_a_later_one_fails():
    torn_down: set[str] = set()

    def boom() -> None:
        raise RuntimeError("x")

    steps = [
        Step("a", lambda: None, lambda: torn_down.add("a")),
        Step("b", lambda: None, boom),
    ]
    with pytest.raises(RuntimeError):
        run_teardown(steps)
    assert torn_down == {"a"}


def test_create_is_safe_to_run_twice():
    created: set[str] = set()
    steps = [Step("a", lambda: created.add("a"), lambda: created.discard("a"))]
    run_create(steps)
    run_create(steps)
    assert created == {"a"}


def test_bootstrap_up_twice_keeps_operator_set_flags(ssm):
    bootstrap.up(ssm)
    put_param(ssm, param_name("flags", "ai_guard"), "true")
    bootstrap.up(ssm)
    assert flag_enabled(ssm, "ai_guard")
    assert not flag_enabled(ssm, "otlp_traces")


def test_bootstrap_down_removes_its_flags_only_and_is_rerunnable(ssm):
    bootstrap.up(ssm)
    put_param(ssm, param_name("l1", "kb_id"), "abc")
    bootstrap.down(ssm)
    bootstrap.down(ssm)
    names = [
        p["Name"]
        for p in ssm.get_parameters_by_path(Path=SSM_PREFIX, Recursive=True)["Parameters"]
    ]
    assert names == [param_name("l1", "kb_id")]
