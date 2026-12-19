import json
import subprocess

import pytest
from typer.testing import CliRunner

from software_factory.cli import app
from software_factory.models import Verification
from software_factory.verification import image_id, verify
from software_factory.workspace import git, snapshot

pytestmark = pytest.mark.docker


@pytest.mark.parametrize(
    ("first", "retries", "expected"),
    [(2, 0, ["passed"]), (1, 1, ["failed", "passed"]), (1, 0, ["failed"])],
)
def test_delivery(repo, tmp_path, example, first, retries, expected):
    (repo / "processor.py").write_text("dirty")
    (repo / "untracked").write_text("keep")
    before = git(repo, "status", "--porcelain")
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    for i in range(retries + 1):
        (fixtures / f"{i + 1}.json").write_bytes(
            (example / f"fixtures/{first + i}.json").read_bytes()
        )
    out = tmp_path / "runs"
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--demo",
            "--repo",
            str(repo),
            "--task",
            str(example / "task.toml"),
            "--verification",
            str(example / "verification.toml"),
            "--fixtures",
            str(fixtures),
            "--max-retries",
            str(retries),
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == int(expected[-1] == "failed"), result.output
    folder = next(out.glob("*/report.json")).parent
    report = json.loads((folder / "report.json").read_text())
    assert [a["status"] for a in report["attempts"]] == expected
    assert report["attempts"][-1]["checks"]["passed"] == (
        6 if expected[-1] == "passed" else 4
    )
    assert report["base_commit"] == git(repo, "rev-parse", "HEAD").decode().strip()
    assert git(repo, "status", "--porcelain") == before
    assert (repo / "processor.py").read_text() == "dirty" and (
        repo / "untracked"
    ).read_text() == "keep"
    clean = tmp_path / "clean"
    snapshot(repo, clean)
    git(clean, "apply", "--check", str(folder / "change.patch"))
    git(clean, "apply", str(folder / "change.patch"))
    assert (clean / "processor.py").read_text() == json.loads(
        (fixtures / f"{len(expected)}.json").read_text()
    )["files"][0]["content"]


def test_isolation_and_timeout(repo, tmp_path, example, monkeypatch):
    spec = Verification.load(example / "verification.toml")
    image = image_id(spec.image)
    monkeypatch.setenv("CODEX_API_KEY", "secret-sentinel")
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "secret-sentinel")
    tests = tmp_path / "test_case.py"
    tests.write_text("def test_case(execute):\n    assert execute([]) is True\n")
    source = repo / "processor.py"
    source.write_text("""import os
from pathlib import Path
assert os.getuid()==65534
assert 'CODEX_API_KEY' not in os.environ
assert 'COPILOT_GITHUB_TOKEN' not in os.environ
assert os.listdir('/sys/class/net')==['lo']
assert not Path('/var/run/docker.sock').exists()
assert not Path('/app/.git/config').exists()
assert not Path('/app/test_case.py').exists()
root = Path('/sys/fs/cgroup')
if (root / 'cgroup.controllers').exists():
    assert (root / 'pids.max').read_text().strip() == '64'
    assert (root / 'memory.max').read_text().strip() == '536870912'
    assert (root / 'memory.swap.max').read_text().strip() == '0'
    quota, period = (root / 'cpu.max').read_text().split()
else:
    # v1 can expose the controller hierarchy or just this container's subtree.
    groups = {}
    for line in Path('/proc/self/cgroup').read_text().splitlines():
        _, controllers, path = line.split(':', 2)
        for controller in controllers.split(','):
            mount = root / controller
            if not mount.is_dir():
                mount = root / controllers
            leaf = mount / path.lstrip('/')
            groups[controller] = leaf if leaf.is_dir() else mount
    assert (groups['pids'] / 'pids.max').read_text().strip() == '64'
    for name in ('memory.limit_in_bytes', 'memory.memsw.limit_in_bytes'):
        assert (groups['memory'] / name).read_text().strip() == '536870912'
    quota = (groups['cpu'] / 'cpu.cfs_quota_us').read_text()
    period = (groups['cpu'] / 'cpu.cfs_period_us').read_text()
assert int(quota) == int(period) > 0
try:
    Path('processor.py').write_text('bad')
except OSError:
    print('true')
""")
    result = verify(repo, spec, tests, image, 10)
    assert result["status"] == "passed", result
    source.write_text("while True: pass")
    assert verify(repo, spec, tests, image, 2)["status"] == "timeout"
    assert not subprocess.check_output(
        ["docker", "ps", "-q", "--filter", f"volume={repo}"]
    ).strip()


def test_project_checks_and_feedback(repo, tmp_path, example):
    from software_factory.models import Check
    from software_factory.verification import verify_candidate

    tests = tmp_path / "test_external.py"
    tests.write_text("def test_external(execute):\n    assert execute([])==[]\n")
    (repo / "test_project.py").write_text("def test_value():\n    assert 1 + 1 == 2\n")
    spec = Verification.load(example / "verification.toml")
    spec.image = "software-factory-python:local"
    image = image_id(spec.image)
    spec.checks = [
        Check(
            name="pytest",
            command=["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"],
        ),
        Check(name="lint", command=["ruff", "check", "."]),
        Check(name="format", command=["ruff", "format", "--check", "."]),
        Check(
            name="custom",
            command=[
                "python",
                "-c",
                "import os; assert os.getuid()==65534; assert not os.getenv('CODEX_API_KEY')",
            ],
        ),
    ]
    result = verify_candidate(repo, spec, tests, image)
    assert result["status"] == "passed", result
    assert [c["exit_code"] for c in result["project_checks"]] == [0] * 4
    spec.checks = [
        Check(
            name="noisy",
            command=["python", "-c", "print('x'*100000);raise SystemExit(9)"],
        ),
        Check(
            name="slow", command=["python", "-c", "while True: pass"], timeout_seconds=2
        ),
    ]
    result = verify_candidate(repo, spec, tests, image)
    assert result["status"] == "failed" and "noisy" in result["output"]
    failure, slow = result["project_checks"]
    assert failure["exit_code"] == 9 and len(failure["output"]) <= 4096
    assert slow["status"] == "timeout" and slow["exit_code"] == 124
    assert not subprocess.check_output(
        ["docker", "ps", "-q", "--filter", f"volume={repo}"]
    ).strip()
    tests.write_text("def test_external(execute):\n    assert execute([])==[42]\n")
    result = verify_candidate(repo, spec, tests, image)
    assert result["status"] == "failed" and "project_checks" not in result


def test_project_failure_triggers_repair(factory, repo, example, tmp_path):
    (repo / "test_validation.py").write_text(
        'from processor import process\n\ndef test_validation():\n    assert process([{"id": ""}]) == []\n'
    )
    git(repo, "add", "test_validation.py")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "validation",
    )
    (tmp_path / "acceptance.py").write_text(
        'def test_dedup(execute):\n    a = {"id":"a","type":"t","payload":{}}\n    assert execute([a,a]) == [a]\n'
    )
    profile = tmp_path / "verification.toml"
    profile.write_text("""image="software-factory-python:local"
command=["python","processor.py"]
tests="acceptance.py"
""")
    factory("onboard", "--repo", repo, "--write")
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--verification",
        profile,
        "--project-checks",
    ).split()[1]
    report = json.loads(factory("inspect", key))
    first, second = report["attempts"]
    assert first["acceptance"]["status"] == "passed" and first["status"] == "failed"
    assert (
        first["project_checks"][0]["exit_code"] == 1
        and "test_validation" in first["feedback"]
    )
    assert (
        second["project_checks"][0]["exit_code"] == 0 and report["status"] == "passed"
    )
    assert json.loads(factory("metrics"))["scripted"]["repair_attempts"] == 1


@pytest.mark.parametrize("stage", ["acceptance", "project", "bundle"])
def test_legacy_termination(repo, tmp_path, stage):
    import sys
    import time

    # The mount identifies only this test's disposable candidate container.
    code = """
from pathlib import Path
import sys
from software_factory import verification
from software_factory.models import Check, Verification
from software_factory.verification.sandbox import verify_import
root = Path(sys.argv[1])
stage = sys.argv[2]
image = "python:3.12-slim"
command = ["sleep", "10"]
suite = root.parent / "test_case.py"
suite.write_text("def test_case(execute): execute(None)\\n")
spec = Verification(image=image,command=command,tests=suite.name)
if stage == "project":
    verification.project_check(root,image,Check(name="slow", command=command))
elif stage == "bundle":
    verify_import(root,spec,suite,image)
else:
    verification.verify(root,spec,suite,image,20)
"""
    with subprocess.Popen([sys.executable, "-c", code, str(repo), stage]) as proc:
        try:
            for _ in range(120):
                identity = subprocess.check_output(
                    ["docker", "ps", "-q", "--no-trunc", "--filter", f"volume={repo}"],
                    text=True,
                ).strip()
                if identity:
                    break
                assert proc.poll() is None
                time.sleep(0.1)
            assert identity
            proc.terminate()
            proc.wait(timeout=15)
            assert subprocess.run(
                ["docker", "inspect", identity], capture_output=True
            ).returncode
        finally:
            if proc.poll() is None:
                proc.kill()
            if identity:
                subprocess.run(["docker", "rm", "-f", identity], capture_output=True)


def interrupt_run(tmp_path, monkeypatch, first):
    import shutil

    # Interrupt exactly one docker run, leaving image lookup and cleanup intact.
    docker = tmp_path / "docker"
    if first:
        (tmp_path / "armed").touch()
    docker.write_text(f"""#!/bin/sh
if [ "$1" = run ]; then
    if [ -f '{tmp_path}/armed' ] && mkdir '{tmp_path}/interrupted' 2>/dev/null; then
        kill -TERM $$
    fi
    touch '{tmp_path}/armed'
fi
exec '{shutil.which("docker")}' "$@"
""")
    docker.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")


@pytest.mark.parametrize("profile", ["legacy", "data"])
@pytest.mark.parametrize("stage", ["baseline", "candidate"])
def test_interrupted_docker_client(
    factory, repo, example, tmp_path, monkeypatch, profile, stage
):
    sample = [] if stage == "baseline" else [None]
    spec = tmp_path / "verification.toml"
    if profile == "data":
        spec.write_text("""version=1
[harness]
capabilities=["data"]
[harness.data]
image="python:3.12-slim"
command=["python","processor.py"]
cases="cases.json"
""")
        (tmp_path / "cases.json").write_text(
            json.dumps([{"input": sample, "expected": []}])
        )
    else:
        spec.write_text("""image="python:3.12-slim"
command=["python","processor.py"]
tests="acceptance.py"
""")
        (tmp_path / "acceptance.py").write_text(
            f"def test_case(execute): assert execute({sample}) == []\n"
        )
    (tmp_path / "1.json").write_bytes((example / "fixtures/2.json").read_bytes())
    with monkeypatch.context() as m:
        interrupt_run(tmp_path, m, first=stage == "baseline")
        key = factory(
            "run",
            "--demo",
            "--repo",
            repo,
            "--task",
            example / "task.toml",
            "--verification",
            spec,
            "--fixtures",
            tmp_path,
            "--max-retries",
            0,
            code=3,
        ).split()[1]
    blocked = json.loads(factory("inspect", key))
    assert blocked["status"] == "blocked" and blocked["attempts"] == []
    if stage == "baseline":
        assert "baseline" not in blocked and not blocked.get("agent_calls")
        factory("resume", key, code=1)
        final = json.loads(factory("inspect", key))
        assert final["baseline"]["status"] == "passed" and not final.get("agent_calls")
        assert final["status"] == "failed"
    else:
        assert blocked["baseline"]["status"] == "failed"
        factory("resume", key)
        final = json.loads(factory("inspect", key))
        assert final["status"] == "passed" and len(final["agent_calls"]) == 1
        assert final["patch_sha256"] == blocked["patch_sha256"]
        assert len(final["attempts"]) == 1


@pytest.mark.parametrize("kind", ["project", "optional", "imported", "service"])
def test_interrupted_check_is_infrastructure(repo, tmp_path, monkeypatch, kind):
    from software_factory import harness, verification
    from software_factory.harness.config import Harness
    from software_factory.models import Check
    from software_factory.verification import sandbox

    interrupt_run(tmp_path, monkeypatch, first=True)
    image = "python:3.12-slim"
    with pytest.raises(RuntimeError, match="Docker"):
        if kind == "project":
            verification.project_check(
                repo, image, Check(name="check", command=["true"])
            )
        elif kind == "imported":
            sandbox.invoke(
                ["docker", "run", "--rm", "--network=none", image, "cat"], []
            )
        elif kind == "optional":
            spec = Harness(
                capabilities=["commands"],
                commands=[
                    dict(image=image, name="extra", command=["true"], required=False),
                    dict(image=image, name="required", command=["true"]),
                ],
            )
            harness.verify(repo, spec, tmp_path, tmp_path)
        else:
            spec = Harness(
                capabilities=["commands"],
                application=dict(
                    image=image, start=["false"], ready_url="http://127.0.0.1:8000"
                ),
                commands=[
                    dict(image=image, name="service", command=["true"], service=True)
                ],
            )
            harness.verify_candidate(
                repo, spec, tmp_path / "acceptance.py", tmp_path, image
            )
