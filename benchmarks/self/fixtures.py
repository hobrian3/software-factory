"""Generate offline controls from committed source without importing target code."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path

EDITS = {
    "discovery": (
        'n.startswith("test_") and n.endswith(".py")',
        '(n.startswith("test_") and n.endswith(".py")) or n.endswith("_test.py")',
    ),
    "events": (
        '"status": status, **details}',
        '"status": status, **details, "run_id": self.path.name}',
    ),
    "metrics": (
        "type(value) in (int, float):",
        "type(value) in (int, float) and value >= 0:",
    ),
}


def generate(repo, output):
    base = subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "HEAD"], text=True
    ).strip()
    for name, (before, after) in EDITS.items():
        definition = tomllib.loads(
            Path(__file__)
            .with_name("task.toml" if name == "events" else name + ".toml")
            .read_text()
        )
        (path,) = definition["allowed_paths"]
        content = subprocess.check_output(
            ["git", "-C", repo, "show", f"{base}:{path}"], text=True
        )
        if content.count(before) != 1:
            raise ValueError(
                f"Review {name} against the new base before using fixtures"
            )
        folder = output / name
        folder.mkdir(parents=True)
        proposal = dict(
            summary="Scripted control",
            files=[dict(path=path, content=content.replace(before, after))],
        )
        (folder / "1.json").write_text(json.dumps(proposal))
    reviews = output / "reviews"
    reviews.mkdir()
    (reviews / "1.json").write_text(
        json.dumps(
            dict(
                schema_version=1,
                verdict="passed",
                summary="Scripted review control",
                findings=[],
            )
        )
    )


if __name__ == "__main__":
    generate(Path(sys.argv[1]), Path(sys.argv[2]))
