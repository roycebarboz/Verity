"""Shared pattern for every Verity provisioning script.

Each layer defines `Step`s (an idempotent create and a matching teardown) and runs them with
`run_create` / `run_teardown`. Resource IDs are passed between layers through SSM under
`SSM_PREFIX`; Datadog features the org may lack sit behind SSM flags that default to off.
"""

import os
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

import boto3
from botocore.exceptions import ClientError

DEFAULT_REGION = "us-east-1"
SSM_PREFIX = "/verity"
FLAGS = ("ai_guard", "otlp_traces", "experiments")


def region() -> str:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or DEFAULT_REGION


def ssm_client(region_name: str | None = None):
    return boto3.client("ssm", region_name=region_name or region())


def param_name(*parts: str) -> str:
    return "/".join([SSM_PREFIX, *parts])


def flag_param(flag: str) -> str:
    if flag not in FLAGS:
        raise KeyError(f"unknown feature flag: {flag}")
    return param_name("flags", flag)


def put_param(ssm, name: str, value: str) -> None:
    ssm.put_parameter(Name=name, Value=value, Type="String", Overwrite=True)


def get_param(ssm, name: str, default: str | None = None) -> str | None:
    try:
        return ssm.get_parameter(Name=name)["Parameter"]["Value"]
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            return default
        raise


def delete_param(ssm, name: str) -> None:
    try:
        ssm.delete_parameter(Name=name)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ParameterNotFound":
            raise


def flag_enabled(ssm, flag: str) -> bool:
    return (get_param(ssm, flag_param(flag), default="false") or "").lower() == "true"


@dataclass(frozen=True)
class Step:
    name: str
    create: Callable[[], None]
    teardown: Callable[[], None]


def run_create(steps: list[Step]) -> None:
    for step in steps:
        print(f"create: {step.name}")
        step.create()


def run_teardown(steps: list[Step]) -> None:
    errors: list[Exception] = []
    for step in reversed(steps):
        print(f"teardown: {step.name}")
        try:
            step.teardown()
        except Exception as e:  # keep going so one failure doesn't strand later resources
            errors.append(e)
    if errors:
        raise errors[0]


def wait_until(
    check: Callable[[], bool], what: str, timeout: int = 600, interval: int = 10
) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out waiting for {what}")
        time.sleep(interval)


@contextmanager
def ignore_client_error(*error_codes: str):
    """Swallow ClientErrors with the given codes (already exists / already gone)."""
    try:
        yield
    except ClientError as e:
        if e.response["Error"]["Code"] not in error_codes:
            raise
