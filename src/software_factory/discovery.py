import json
import re
import tomllib
from pathlib import Path

_LIMIT = 1024 * 1024
_NAME = re.compile(
    r"\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?=\s*(?:$|[\[<>=!~@;(]))"
)


def _read(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT:
        return ""
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    return data.decode("utf-8") if len(data) <= _LIMIT else ""


def discover(root: Path) -> dict:
    """Inspect local metadata without running repository code."""
    root = root.absolute()
    if any(p.is_symlink() for p in reversed(root.parents)) or root.is_symlink():
        raise ValueError("Repository path contains a symlink")
    entries = {p.name: p for p in root.iterdir() if not p.is_symlink()}
    files = {name for name, path in entries.items() if path.is_file()}
    dirs = {name for name, path in entries.items() if path.is_dir()}
    manifests = files & {"pyproject.toml", "setup.py", "setup.cfg", "Pipfile"}
    manifests.update(
        n for n in files if n.startswith("requirements") and n.endswith((".txt", ".in"))
    )
    locks = files & {"uv.lock", "poetry.lock", "Pipfile.lock"}
    python = bool(
        manifests
        or locks
        or dirs & {"src", "tests"}
        or any(n.endswith(".py") for n in files)
    )

    metadata = tomllib.loads(_read(root / "pyproject.toml"))
    project = metadata.get("project", {})
    tool = metadata.get("tool", {})
    if not isinstance(project, dict) or not isinstance(tool, dict):
        raise ValueError("Invalid pyproject tables")
    requires = project.get("requires-python")
    if not isinstance(requires, str) or not re.fullmatch(
        r"[0-9.*<>=!~, +\-aAbBcCrRfFpPvV]+", requires
    ):
        requires = None
    dependencies = project.get("dependencies", [])
    names = []
    if isinstance(dependencies, list):
        for item in dependencies:
            if isinstance(item, str) and (match := _NAME.match(item)):
                names.append(match[1])

    for name in sorted(manifests):
        if name.startswith("requirements"):
            for line in _read(root / name).splitlines():
                if match := _NAME.match(line):
                    names.append(match[1])
    manager = "pip" if manifests else "unknown"
    if "uv.lock" in locks or "uv" in tool:
        manager = "uv"
    elif "poetry.lock" in locks or "poetry" in tool:
        manager = "poetry"
    elif "Pipfile.lock" in locks or "Pipfile" in manifests:
        manager = "pipenv"

    checks = set()
    if "tests.py" in files:
        checks.add("unittest")
    if (
        "tests" in dirs
        or "pytest.ini" in files
        or "pytest" in tool
        or any(n.startswith("test_") and n.endswith(".py") for n in files)
    ):
        checks.add("pytest")
    if "ruff" in tool or files & {"ruff.toml", ".ruff.toml"}:
        checks.update(("ruff-check", "ruff-format"))

    ci = files & {".gitlab-ci.yml", ".travis.yml", "azure-pipelines.yml", "Jenkinsfile"}
    if ".circleci" in dirs:
        config = root / ".circleci/config.yml"
        if not config.is_symlink() and config.is_file():
            ci.add(".circleci/config.yml")
    workflows = root / ".github/workflows"
    if ".github" in dirs and not workflows.is_symlink() and workflows.is_dir():
        for path in workflows.iterdir():
            if (
                path.suffix not in {".yml", ".yaml"}
                or path.is_symlink()
                or not path.is_file()
            ):
                continue
            ci.add(path.relative_to(root).as_posix())
            content = _read(path)
            if re.search(r"\bpytest\b", content):
                checks.add("pytest")
            if re.search(r"-m\s+unittest\b", content):
                checks.add("unittest")
            for action in re.findall(r"\bruff[ \t]+(check|format)\b", content):
                checks.add(f"ruff-{action}")

    node = "package.json" in files
    scripts = {}
    if node:
        manifests.add("package.json")
        locks.update(
            files
            & {
                "package-lock.json",
                "npm-shrinkwrap.json",
                "yarn.lock",
                "pnpm-lock.yaml",
            }
        )
        package = json.loads(_read(root / "package.json") or "{}")
        if not isinstance(package, dict) or not isinstance(
            package.get("scripts", {}), dict
        ):
            raise ValueError("Expected package.json with a scripts object")
        if manager == "unknown":
            manager = (
                "pnpm"
                if "pnpm-lock.yaml" in locks
                else "yarn"
                if "yarn.lock" in locks
                else "npm"
            )
        scripts = {
            key: [manager if manager in ("yarn", "pnpm") else "npm", "run", key]
            for key in ("test", "lint", "build", "typecheck", "dev", "test:e2e")
            if isinstance(package.get("scripts", {}).get(key), str)
            and package["scripts"][key].strip()
        }
    return {
        "language": "javascript"
        if node and "pyproject.toml" not in files
        else "python"
        if python
        else "unknown",
        "package_manager": manager,
        "suggested_commands": scripts,
        "dependency_files": sorted(manifests),
        "lock_files": sorted(locks),
        "requires_python": requires,
        "dependencies": sorted(set(names)),
        "environment_keys": sorted(
            set(
                re.findall(
                    r"(?m)^(?:export )?([A-Za-z_][A-Za-z_0-9]*)=",
                    _read(root / ".env.example"),
                )
            )
        ),
        "ci_files": sorted(ci),
        "suggested_checks": sorted(checks),
        "limitations": [
            "Review dependencies and installation requirements before use.",
            "Review suggested checks and define independent acceptance checks.",
        ],
    }
