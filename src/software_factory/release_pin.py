"""Read the immutable workflow revision shipped in tagged distributions only."""

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def default_pin() -> str:
    error = "No valid release pin. Supply a reviewed --factorylight-sha"
    try:
        data = Path(__file__).with_name("release-pin.txt").read_bytes()
        tag = "v" + version("software-factory")
    except (OSError, PackageNotFoundError) as exc:
        raise ValueError(error) from exc
    match = re.fullmatch(rb"(v[0-9]+\.[0-9]+\.[0-9]+) ([0-9a-f]{40})\n", data)
    if not match or match[1].decode() != tag or match[2] == b"0" * 40:
        raise ValueError(error)
    return match[2].decode()
