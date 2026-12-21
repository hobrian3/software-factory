"""Local GitHub discovery and private, checkout-bound operator approvals."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import tomllib
from pathlib import Path

from . import updates, workspace
from .artifacts import now


def api(endpoint, payload=None, *, host="github.com", method="POST"):
    if updates.offline():
        raise ValueError("GitHub unavailable offline")
    # No repository configuration, prompts, credentials in arguments or raw errors.
    args = ["gh", "api", "--hostname", host, endpoint]
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "HOME",
            "GH_CONFIG_DIR",
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "XDG_CONFIG_HOME",
        )
        if k in os.environ
    }
    env.update(GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1")
    try:
        if payload is not None:
            args.extend(["--method", method, "--input", "-"])
        result = subprocess.run(
            args,
            cwd="/",
            env=env,
            input=json.dumps(payload).encode() if payload is not None else b"",
            capture_output=True,
            check=True,
            timeout=30,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        message = "GitHub request unavailable. Check gh authentication"
        if payload is not None:
            message += (
                ". Reconcile the issue"
                if endpoint.endswith("/issues")
                else ". Reconcile the draft"
            )
        raise ValueError(message) from None


NAME = r"[a-z0-9][a-z0-9_.-]*"


def location(repo, issue_home=None):
    root = (
        Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "software-factory"
    )
    common = Path(
        os.fsdecode(
            workspace.git(
                repo, "rev-parse", "--path-format=absolute", "--git-common-dir"
            ).removesuffix(b"\n")
        )
    ).resolve()
    if (
        not root.is_absolute()
        or (root / "github").is_symlink()
        or root.resolve().is_relative_to(repo)
        or root.resolve().is_relative_to(common.parent)
    ):
        raise ValueError("Keep GitHub settings outside the repository")
    info = common.stat()
    key = hashlib.sha256(
        os.fsencode(common) + f":{info.st_dev}:{info.st_ino}".encode()
    ).hexdigest()
    directory = root / "github"
    if directory.exists() and (
        directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077
    ):
        raise ValueError(
            "Use an operator-owned private GitHub approval directory (chmod 700)"
        )
    if issue_home is not None:
        if not issue_home.is_absolute():
            raise ValueError("Use an absolute private state home")
        key += (
            ".issues-" + hashlib.sha256(os.fsencode(issue_home.resolve())).hexdigest()
        )
    return root, directory / (key + ".json")


def read_private(path):
    if not path.exists():
        return None
    info = path.stat()
    if (
        path.is_symlink()
        or not path.is_file()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_size > 16384
    ):
        raise ValueError(
            "Use a private operator-owned GitHub configuration file (chmod 600)"
        )
    return path.read_text()


def identity(repo, remote=None):
    root, _ = location(repo)
    try:
        config = tomllib.loads(read_private(root / "github.toml") or "")
        hosts = config.get("enterprise_hosts", [])
        if (
            set(config) - {"enterprise_hosts", "remote"}
            or not isinstance(hosts, list)
            or not all(
                isinstance(h, str) and re.fullmatch(NAME, h) and ".." not in h
                for h in hosts
            )
        ):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(
            "Check private github.toml permissions, remote and enterprise_hosts"
        ) from None
    names = workspace.git(repo, "remote").decode().splitlines()
    remote = (
        remote
        or config.get("remote")
        or ("origin" if "origin" in names else names[0] if len(names) == 1 else None)
    )
    if (
        not remote
        or not isinstance(remote, str)
        or remote not in names
        or not re.fullmatch(r"[a-zA-Z0-9_.-]+", remote)
    ):
        raise ValueError("No unique GitHub remote. Select --github-remote NAME")
    url = (
        workspace.git(repo, "config", "--local", "--get-all", f"remote.{remote}.url")
        .decode()
        .removesuffix("\n")
        .lower()
    )
    match = re.fullmatch(
        rf"(?:https://({NAME})/|ssh://git@({NAME})(?::[0-9]+)?/|git@({NAME}):)({NAME}/{NAME})",
        url.removesuffix("/").removesuffix(".git"),
    )
    if not match:
        raise ValueError("Use a credential-free HTTPS or SSH GitHub remote")
    host = next(x for x in match.groups()[:3] if x)
    if host not in ["github.com", *hosts]:
        raise ValueError("Git host is not approved in github.toml")
    return dict(host=host, target=match[4], remote=remote)


def destination(repo, target, base):
    found = identity(repo)
    if found["target"] != target.lower():
        raise ValueError("GitHub target must match the repository remote")
    return dict(**found, base=branch(repo, base))


def branch(repo, base):
    if not isinstance(base, str) or not re.fullmatch(
        r"[A-Za-z0-9_][A-Za-z0-9_./-]*", base
    ):
        raise ValueError("Invalid GitHub base branch")
    workspace.git(repo, "check-ref-format", "refs/heads/" + base)
    return base


def read(repo, *, issue_home=None):
    _, path = location(repo, issue_home)
    raw = read_private(path)
    if raw is None:
        return None
    try:
        record = json.loads(raw)
        if not isinstance(record, dict) or set(record) != {
            "host",
            "remote",
            "target",
            "base",
            "repository_id",
            "approved_at",
        }:
            raise ValueError
        return record
    except ValueError:
        raise ValueError("Invalid GitHub approval. Disable and reapprove") from None


def recheck(repo, record, *, issue_home=None):
    if "approved_at" in record and read(repo, issue_home=issue_home) != record:
        raise ValueError("GitHub approval changed. Submit a new delivery")
    if not identity(repo, record["remote"]).items() <= record.items():
        raise ValueError("Remote changed. Renew GitHub approval")
    branch(repo, record["base"])


def matches(plan, metadata, *, issues=False):
    return (
        type(metadata.get("id")) is int
        and metadata["id"] == plan["repository_id"]
        and metadata.get("default_branch") == plan["base"]
        and (
            metadata.get("has_issues") is True
            if issues
            else metadata.get("permissions", {}).get("push") is True
        )
        and not metadata.get("archived")
    )


def inspect(
    repo, *, online=False, remote=None, approve=None, disable=False, issue_home=None
):
    data = dict(approval="disabled", authentication="unchecked", permission="unchecked")
    try:
        issues = issue_home is not None
        if issues:
            data["capability"] = "issues"
        _, path = location(repo, issue_home)
        if disable:
            if approve or remote:
                raise ValueError("Disable each approval separately")
            path.unlink(missing_ok=True)
            return data
        saved = read(repo, issue_home=issue_home)
        if saved:
            data["approval"] = "renew_required"
        found = identity(repo, remote or (saved and saved["remote"]))
        data.update(found)
        if saved and found.items() <= saved.items():
            data.update(approval="approved", base=saved["base"])
        if not online and not approve:
            return data
        if updates.offline():
            raise ValueError("GitHub checks unavailable offline")
        host, target = found["host"], found["target"]
        data["authentication"] = "unavailable"
        api("user", host=host)
        data["authentication"] = "authenticated"
        metadata = api("repos/" + target, host=host)
        base = branch(repo, metadata.get("default_branch"))
        if (
            metadata.get("full_name", "").lower() != target
            or type(metadata.get("id")) is not int
        ):
            raise ValueError("GitHub repository identity mismatch")
        data.update(base=base, proposal=host + "/" + target, permission="unavailable")
        record = dict(**found, base=base, repository_id=metadata["id"])
        if saved and not record.items() <= saved.items():
            data["approval"] = "renew_required"
        if not matches(record, metadata, issues=issues):
            if issues:
                raise ValueError("Need an active repository with GitHub Issues enabled")
            raise ValueError("Need repository push permission on an active repository")
        data["permission"] = "issue_write_unverified" if issues else "push"
        if approve:
            if approve.lower() != data["proposal"]:
                raise ValueError("Confirm the proposed HOST/OWNER/REPO exactly")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if (
                path.parent.is_symlink()
                or path.parent.stat().st_uid != os.getuid()
                or path.parent.stat().st_mode & 0o077
            ):
                raise ValueError(
                    "Use an operator-owned private GitHub approval directory (chmod 700)"
                )
            with tempfile.NamedTemporaryFile(
                mode="w", dir=path.parent, delete=False
            ) as f:
                json.dump(dict(**record, approved_at=now()), f)
            os.replace(f.name, path)
            data["approval"] = "approved"
    except (
        OSError,
        subprocess.SubprocessError,
        TypeError,
        AttributeError,
        UnicodeError,
    ):
        data["issue"] = "GitHub configuration or tooling unavailable"
    except ValueError as exc:
        data["issue"] = str(exc)
    return data
