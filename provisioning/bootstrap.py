"""Layer 0: the SSM feature flags every later layer reads.

    python -m provisioning.bootstrap up|down
"""

import sys

from provisioning.common import (
    FLAGS,
    SSM_PREFIX,
    Step,
    delete_param,
    get_param,
    param_name,
    put_param,
    run_create,
    run_teardown,
    ssm_client,
)


def _create_flag(ssm, flag: str) -> None:
    name = param_name("flags", flag)
    if get_param(ssm, name) is None:  # never clobber a value the operator set
        put_param(ssm, name, "false")


def _steps(ssm) -> list[Step]:
    return [
        Step(
            f"flag {flag}",
            lambda flag=flag: _create_flag(ssm, flag),
            lambda flag=flag: delete_param(ssm, param_name("flags", flag)),
        )
        for flag in FLAGS
    ]


def up(ssm) -> None:
    run_create(_steps(ssm))


def down(ssm) -> None:
    run_teardown(_steps(ssm))
    # Sweep anything other layers left under the prefix.
    for page in ssm.get_paginator("get_parameters_by_path").paginate(
        Path=SSM_PREFIX, Recursive=True
    ):
        for p in page["Parameters"]:
            delete_param(ssm, p["Name"])


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("up", "down"):
        sys.exit("usage: python -m provisioning.bootstrap up|down")
    {"up": up, "down": down}[action](ssm_client())
