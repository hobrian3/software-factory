"""Check Docker capabilities before resolving a verification image."""

import subprocess

from .. import verification


def check_engine():
    # Docker can warn and discard requested limits when a controller is absent.
    template = (
        "{{.OSType}} {{.CgroupVersion}}"
        "{{if not (and .MemoryLimit .SwapLimit .PidsLimit .CPUCfsPeriod .CPUCfsQuota)}}"
        " limited{{end}}"
    )
    engine = subprocess.check_output(
        ["docker", "info", "--format", template],
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=10,
    ).strip()
    if engine in {"linux 1 limited", "linux 2 limited"}:
        raise ValueError("Docker must support CPU quotas, memory, swap and PID limits.")
    if engine not in {"linux 1", "linux 2"}:
        raise ValueError("Use a Linux Docker engine with cgroup v1 or v2.")


def image_id(image: str) -> str:
    check_engine()
    return verification.image_id(image)
