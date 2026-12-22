import json
import os
import sqlite3
import subprocess
import sys

import pytest

from software_factory import github, improvements, observations
from software_factory.workspace import git

DEST = "github.com/demo/target"


@pytest.fixture
def issues(factory, repo, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("FACTORY_OFFLINE", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    git(repo, "remote", "add", "origin", "git@github.com:demo/target.git")
    gh = tmp_path / "gh"
    gh.write_text("""#!/usr/bin/env python3
import json,sys
from pathlib import Path
root=Path(__file__).parent
mode=(root/'mode').read_text()
endpoint=sys.argv[4]
if endpoint=='user':
    print('{}')
elif endpoint=='repos/demo/target':
    print(json.dumps(dict(id=2 if mode=='changed' else 1, default_branch='main',
        full_name='demo/target',has_issues=mode!='disabled', permissions=dict(push=mode=='push'))))
elif endpoint=='repos/demo/target/issues' and 'POST' in sys.argv:
    with (root/'posts').open('a') as f:
        print(json.dumps(json.load(sys.stdin)),file=f)
    if mode=='lost':
        sys.exit(1)
    print('{"number":71}')
else:
    (root/'unexpected').touch()
    sys.exit(1)
""")
    gh.chmod(0o700)
    mode = tmp_path / "mode"
    mode.write_text("reader")
    return ("onboard", "--repo", repo), mode


def test_issue_scope(factory, issues, tmp_path, repo, monkeypatch, example):
    onboard, mode = issues
    home = tmp_path / "state"
    assert "push permission" in factory(*onboard, "--approve-drafts", DEST, code=2)
    assert "approvals separately" in factory(
        *onboard, "--approve-issues", DEST, "--approve-drafts", DEST, code=2
    )
    assert "Confirm the proposed" in factory(
        *onboard, "--approve-issues", "wrong", code=2
    )
    mode.write_text("disabled")
    assert "Issues enabled" in factory(*onboard, "--approve-issues", DEST, code=2)
    mode.write_text("reader")
    assert "issue_write_unverified" in factory(*onboard, "--approve-issues", DEST)
    assert github.read(repo, issue_home=home)
    assert github.read(repo, issue_home=tmp_path / "other") is None
    for path in (home, tmp_path / "other"):
        monkeypatch.setenv("FACTORY_HOME", str(path))
        key = factory(
            "run",
            "--repo",
            repo,
            "--task",
            example / "task.toml",
            "--queue-only",
            "--agent",
            "codex",
            "--review",
            "enforced",
        ).split()[1]
        assert "draft_pr" not in json.loads(factory("inspect", key))
    monkeypatch.setenv("FACTORY_HOME", str(home))
    mode.write_text("push")
    factory(*onboard, "--approve-drafts", DEST)
    factory(*onboard, "--disable-issues")
    assert github.read(repo) and not github.read(repo, issue_home=home)
    factory(*onboard, "--approve-issues", DEST)
    factory(*onboard, "--disable-drafts")
    assert github.read(repo, issue_home=home) and not github.read(repo)


@pytest.mark.parametrize("mode", ["reader", "lost", "revoked"])
def test_issue_reservation(factory, issues, tmp_path, repo, example, monkeypatch, mode):
    onboard, control = issues
    out = tmp_path / "state"
    observations.event("onboarding", "unsupported", repo, out=out)
    policy = out / "improvements.toml"
    policy.write_text(
        f'checkout="{repo}"\ndestination="{DEST}"\nissues=true\ndrafts=false\n'
    )
    policy.chmod(0o600)
    factory(*onboard, "--approve-issues", DEST)
    cmd = ("improvements", "--json")
    key = json.loads(factory(*cmd, "list"))[0]["id"]
    monkeypatch.setattr(improvements, "image_id", lambda _: "fixture")
    monkeypatch.setattr(
        improvements, "exercise", lambda *_: dict(status="failed", checks={"failed": 1})
    )
    factory(*cmd, "propose", key)
    factory(
        *cmd,
        "approve",
        key,
        "--task",
        example / "task.toml",
        "--verification",
        example / "verification.toml",
    )
    factory(*cmd, "reproduce", key)
    submit = (*cmd, "issue", key, "--submit", "--authorized")
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    assert "explicit export authorization" in factory(*submit, code=2)
    monkeypatch.delenv("FACTORY_OFFLINE")
    for value in ("changed", "disabled"):
        control.write_text(value)
        expected = "identity changed" if value == "changed" else "Issues enabled"
        assert expected in factory(*submit, code=2)
    control.write_text(mode)
    git(repo, "remote", "set-url", "origin", "git@github.com:other/target.git")
    assert "Remote changed" in factory(*submit, code=2)
    git(repo, "remote", "set-url", "origin", "git@github.com:demo/target.git")
    posts = tmp_path / "posts"
    assert not posts.exists()
    if mode == "revoked":
        factory(*onboard, "--disable-issues")
        assert "approved GitHub checkout" in factory(*submit, code=2)
        factory(*onboard, "--approve-issues", DEST)
        assert "approved GitHub checkout" in factory(*submit, code=2)
        assert not posts.exists()
        return
    children = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from software_factory.cli import app; app()",
                *submit,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for _ in range(2)
    ]
    output = "".join(child.communicate(timeout=30)[0] for child in children)
    lost = mode == "lost"
    assert sorted(child.returncode for child in children) == (
        [2, 2] if lost else [0, 2]
    ), output
    if lost:
        assert "Issue submission uncertain" in output and "draft" not in output.lower()
    control.write_text("reader")
    assert "Search open and closed" in factory(*submit, code=2)
    assert json.loads(factory(*cmd, "inspect", key))["issue"] == (
        "uncertain" if lost else 71
    )
    assert len(posts.read_text().splitlines()) == 1
    assert not (tmp_path / "unexpected").exists()
    with sqlite3.connect(out / "tasks.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)
