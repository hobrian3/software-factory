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
assert Path('/sys/fs/cgroup/pids.max').read_text().strip()=='64'
assert Path('/sys/fs/cgroup/memory.max').read_text().strip()=='536870912'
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
