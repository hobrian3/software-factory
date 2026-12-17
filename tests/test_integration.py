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
    tests = tmp_path / "test_case.py"
    tests.write_text("def test_case(execute):\n    assert execute([]) is True\n")
    source = repo / "processor.py"
    source.write_text("""import os
from pathlib import Path
assert os.getuid()==65534
assert 'CODEX_API_KEY' not in os.environ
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
