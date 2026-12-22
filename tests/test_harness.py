import json
import shlex
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from software_factory import harness
from software_factory.harness.config import Job, Profile, inputs
from software_factory.workspace import git

WEB = Path(__file__).parents[1] / "examples/annotations"


def commit(repo):
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-m",
        "setup",
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(image="--help"),
        dict(env={"TOKEN": "secret"}),
        dict(cwd="../"),
        dict(memory_mb=5000),
        dict(command=["-v"]),
        dict(timeout_seconds=0),
    ],
)
def test_limits(bad):
    with pytest.raises(ValueError):
        Job(**({"name": "test", "image": "runtime", "command": ["true"]} | bad))


def test_profile_policy(tmp_path, repo, factory):
    config = WEB / "verification.toml"
    with pytest.raises(ValueError):
        Profile.model_validate({**Profile.load(config).model_dump(), "version": 2})
    spec = Profile.load(config).harness
    spec.browser.baseline = None
    (tmp_path / "scenario.py").write_text("def test_screen(page): page.screenshot()")
    with pytest.raises(ValueError, match="assertion"):
        inputs(tmp_path / "profile", spec, repo)
    spec.application.ready_url = "https://example.com"
    with pytest.raises(ValueError):
        Profile.model_validate(dict(version=1, harness=spec.model_dump()))
    (repo / "package.json").write_text(
        '{"scripts":{"dev":"touch untrusted","test":"touch untrusted"}}'
    )
    info = json.loads(factory("onboard", "--repo", repo))
    assert info["suggested_commands"]["test"] == ["npm", "run", "test"]
    assert info["package_manager"] == "npm"
    assert not (repo / "untrusted").exists()
    assert "Missing verification profile" in factory("verify", "--repo", repo, code=2)


@pytest.mark.parametrize(
    "raw",
    [b"{}", b"xxx", b'{"files":{"../x.png":"AA=="}}', b'{"files":{"0.zip":"bad"}}'],
)
def test_invalid_media(raw):
    with pytest.raises(ValueError, match="Malformed"):
        harness.decode(raw)


@pytest.mark.docker
def test_browser_repair(factory, tmp_path):
    repo = shutil.copytree(WEB / "repo", tmp_path / "web")
    git(repo, "init")
    commit(repo)
    doctor = json.loads(
        factory("doctor", "--repo", repo, "--verification", WEB / "verification.toml")
    )
    assert doctor["browser"]["playwright"] == "1.56.0"
    line = factory(
        "run",
        "--repo",
        repo,
        "--task",
        WEB / "task.toml",
        "--demo",
        "--max-retries",
        "1",
    )
    key = line.split()[1]
    report = json.loads(factory("inspect", key))
    bad, good = report["attempts"]
    assert report["status"] == "passed"
    assert bad["project_checks"][0]["checks"] == dict.fromkeys(
        [
            "test_filter",
            "test_selection_after_refresh",
            "test_annotation_target",
            "visual",
        ],
        "AssertionError",
    )
    assert "test_filter" not in bad["feedback"]
    assert set(good["project_checks"][0]["checks"].values()) == {"passed"}
    folder = tmp_path / "state" / key
    files = folder / "attempts/001/evidence"
    assert (files / "3-diff.png").stat().st_size
    assert (files / "0.aria").stat().st_size
    with zipfile.ZipFile(files / "0.zip") as archive:
        assert archive.read("trace.network") == b""
        assert b'"params"' not in archive.read("trace.trace")
    assert "app.js" in factory("diff", key)
    assert json.loads(factory("replay", key))["matches"]
    assert "private" in factory(
        "bundle", "create", key, "--output", tmp_path / "export.tar", code=2
    )
    assert not git(repo, "status", "--porcelain")
    (folder / "approved.png").write_bytes(b"changed")
    assert "integrity mismatch" in factory("replay", key, code=2)


@pytest.mark.docker
def test_local_data(factory, repo, example, tmp_path):
    args = ["verify", "--repo", repo, "--verification", example / "data.toml", "--json"]
    bad = json.loads(factory(*args, code=1))
    assert json.loads(factory("replay", bad["run_id"], code=1))["matches"]
    correct = json.loads((example / "fixtures/2.json").read_text())["files"][0][
        "content"
    ]
    (repo / "processor.py").write_text(correct)
    (repo / "notes.txt").write_text("local edit")
    before = git(repo, "status", "--porcelain")
    result = json.loads(factory(*args))
    assert result["agent"] == "none" and result["mode"] == "independent"
    assert "notes.txt" in factory("diff", result["run_id"])
    assert git(repo, "status", "--porcelain") == before
    assert json.loads(factory("replay", result["run_id"]))["matches"]
    assert "only to development" in factory(*args, "--capability", "data", code=2)
    assert json.loads(factory("metrics"))["verification"]["total_runs"] == 2
    assert (
        json.loads(
            factory("verify", "--repo", repo, "--task", example / "task.toml", "--json")
        )["status"]
        == "passed"
    )


@pytest.mark.docker
def test_development(factory, repo, monkeypatch):
    monkeypatch.setenv("PRIVATE_TOKEN", "hidden")
    config = repo / ".factory/config.toml"
    config.parent.mkdir()
    config.write_text("""version=1
[harness]
capabilities=["commands"]
[[harness.commands]]
name="boundaries"
image="python:3.12-slim"
command=["sh","-ec","test -z \\"$PRIVATE_TOKEN\\" && test ! -e /var/run/docker.sock && test ! -w /app && test ! -e /app/.git/config && test $LABEL = local"]
env={LABEL="local"}
[[harness.commands]]
name="extra"
image="python:3.12-slim"
required=false
command=["false"]
""")
    commit(repo)
    r = json.loads(
        factory("verify", "--repo", repo, "--capability", "commands", "--json")
    )
    assert (
        r["mode"] == "development"
        and r["attempts"][0]["project_checks"][1]["status"] == "failed"
    )
    assert json.loads(factory("replay", r["run_id"]))["matches"]
    config.write_text("checks=[]")
    assert "Commit reviewed" in factory("verify", "--repo", repo, code=2)


@pytest.mark.docker
def test_service_failures(repo, tmp_path, monkeypatch):
    spec = Profile.load(WEB / "verification.toml").harness
    spec.application.timeout_seconds = 2
    spec.browser.baseline = None
    (tmp_path / "acceptance.py").write_bytes((WEB / "scenario.py").read_bytes())
    names = []
    build = harness.container_command

    def track(root, image, name, argv):
        names.append(name)
        return build(root, image, name, argv)

    monkeypatch.setattr(harness, "container_command", track)
    spec.application.ready_url = "http://127.0.0.1:8001"
    with pytest.raises(RuntimeError, match="readiness"):
        harness.verify(repo, spec, tmp_path, tmp_path)
    spec.application.start = ["false"]
    with pytest.raises(RuntimeError, match="Application"):
        harness.verify(repo, spec, tmp_path, tmp_path)
    spec.browser.headless = False
    assert harness.browser_check(spec, None)["chromium"]
    spec.browser.headless = True
    spec.browser.env = {"PLAYWRIGHT_BROWSERS_PATH": "/missing"}
    with pytest.raises(RuntimeError, match="binaries"):
        harness.browser_check(spec, None)
    spec.browser.env = {}
    spec.browser.image = "python:3.12-slim"
    with pytest.raises(RuntimeError, match="Browser worker failed"):
        harness.browser_check(spec, None)
    with (
        pytest.raises(KeyboardInterrupt),
        harness.process(repo, spec.application, ["sleep", "30"]) as (_, proc),
    ):
        import time

        time.sleep(0.5)
        raise KeyboardInterrupt
    assert proc.poll() is not None
    assert not set(names).intersection(
        subprocess.check_output(
            ["docker", "ps", "-a", "--format", "{{.Names}}"], text=True
        ).split()
    )


@pytest.mark.docker
def test_service_command_and_timeout(repo, tmp_path):
    spec = Profile.load(WEB / "verification.toml").harness
    settings = dict(
        application=spec.application,
        capabilities=["commands"],
        commands=[
            Job(
                image="python:3.12-slim",
                name="http",
                service=True,
                command=[
                    "python",
                    "-c",
                    "import urllib.request; assert urllib.request.urlopen('http://127.0.0.1:8000/').status==200",
                ],
            ),
            Job(
                image="python:3.12-slim",
                name="hang",
                command=["sleep", "10"],
                timeout_seconds=1,
            ),
        ],
    )
    profile = Profile(version=1, harness=settings)
    report = harness.verify(repo, profile.harness, tmp_path, tmp_path)
    assert [row["status"] for row in report["project_checks"]] == ["passed", "timeout"]
    assert report["status"] == "failed" and report["duration_seconds"] < 10


def test_duplicate_scenario_cannot_hide_an_assertion(tmp_path, repo):
    spec = Profile.load(WEB / "verification.toml").harness
    spec.browser.baseline = None
    (tmp_path / "scenario.py").write_text(
        "def test_save(page): assert page.title() == 'Saved'\n"
        "def test_save(page): page.screenshot()\n"
    )
    with pytest.raises(ValueError, match="Duplicate browser test"):
        inputs(tmp_path / "profile", spec, repo)


def test_verify_error_is_json(factory, repo):
    result = json.loads(factory("verify", "--repo", repo, "--json", code=2))
    assert result["status"] == "unavailable" and "--task" in result["error"]


@pytest.mark.docker
def test_permissions_and_replay(factory, repo, example):
    import os

    args = ["verify", "--repo", repo, "--verification", example / "data.toml", "--json"]
    processor = repo / "processor.py"
    processor.write_text(
        json.loads((example / "fixtures/2.json").read_text())["files"][0]["content"]
    )
    processor.chmod(0o600)
    previous = os.umask(0o077)
    try:
        result = json.loads(factory(*args))
    finally:
        os.umask(previous)
    assert processor.stat().st_mode & 0o777 == 0o600
    assert json.loads(factory("replay", result["run_id"]))["matches"]


@pytest.mark.docker
def test_visual_difference_obeys_retention(tmp_path, factory):
    repo = shutil.copytree(WEB / "repo", tmp_path / "app")
    git(repo, "init")
    commit(repo)
    profile = tmp_path / "verification.toml"
    profile.write_text(
        (WEB / "verification.toml")
        .read_text()
        .replace('screenshots = "always"', 'screenshots = "never"')
    )
    for name in ("scenario.py", "approved.png"):
        shutil.copy(WEB / name, tmp_path / name)
    result = json.loads(
        factory("verify", "--repo", repo, "--verification", profile, "--json", code=1)
    )
    attempt = result["attempts"][0]
    assert attempt["project_checks"][0]["checks"]["visual"] == "AssertionError"
    assert not any(name.endswith((".png", ".aria")) for name in attempt["evidence"])


@pytest.mark.docker
def test_candidate_startup_failure_consumes_attempt(tmp_path, factory):
    repo = shutil.copytree(WEB / "repo", tmp_path / "app")
    git(repo, "init")
    commit(repo)
    # The first proposal fails this service's startup check.
    command = [
        "python",
        "-B",
        "-c",
        "from pathlib import Path; import http.server; "
        "assert 'red' not in Path('app.js').read_text(); "
        "http.server.test(HandlerClass=http.server.SimpleHTTPRequestHandler,bind='127.0.0.1',port=8000)",
    ]
    profile = tmp_path / "verification.toml"
    profile.write_text(
        "\n".join(
            "start = " + json.dumps(command) if line.startswith("start =") else line
            for line in (WEB / "verification.toml").read_text().splitlines()
        )
    )
    for name in ("scenario.py", "approved.png"):
        shutil.copy(WEB / name, tmp_path / name)
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        WEB / "task.toml",
        "--verification",
        profile,
        "--max-retries",
        "0",
        code=1,
    ).split()[1]
    report = json.loads(factory("inspect", key))
    assert len(report["agent_calls"]) == len(report["attempts"]) == 1
    assert report["attempts"][0]["project_checks"][0]["name"] == "application"
    assert json.loads(factory("replay", key, code=1))["matches"]


@pytest.mark.docker
def test_verify_warns_about_assume_unchanged(repo, example, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from software_factory.cli import app

    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "state"))
    args = ["verify", "--repo", str(repo), "--verification", str(example / "data.toml")]
    processor = repo / "processor.py"
    git(repo, "update-index", "--assume-unchanged", "processor.py")
    corrected = json.loads((example / "fixtures/2.json").read_text())["files"][0][
        "content"
    ]
    processor.write_text(corrected)
    index = git(repo, "ls-files", "-v", "-z")
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 1 and json.loads(result.stdout)["status"] == "failed"
    assert "assume-unchanged" in result.stderr and "git ls-files -v" in result.stderr
    assert git(repo, "ls-files", "-v", "-z") == index
    assert processor.read_text() == corrected

    git(repo, "update-index", "--no-assume-unchanged", "processor.py")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0 and "assume-unchanged" not in result.stderr


def test_rejected_profile_is_private(factory, repo, example, tmp_path):
    from software_factory.harness.config import parse

    secret = "SYNTHETIC_PRIVATE_CANARY"
    profile = tmp_path / "verification.toml"
    profile.write_text(
        (example / "data.toml").read_text() + f'env={{API_TOKEN="{secret}"}}\n'
    )
    args = ["--repo", repo, "--verification", profile]
    outputs = [
        factory("verify", *args, code=2),
        factory("verify", *args, "--json", code=2),
        factory("doctor", *args, code=2),
        factory("run", "--demo", "--task", example / "task.toml", *args, code=2),
    ]
    with pytest.raises(ValueError) as error:
        parse(profile.read_bytes())
    outputs.append(str(error.value))
    if hasattr(error.value, "json"):
        outputs.append(error.value.json())
    profile.write_text(
        (example / "verification.toml").read_text() + f'\npassword="{secret}"\n'
    )
    outputs.append(factory("verify", *args, "--json", code=2))
    with pytest.raises(ValueError) as legacy:
        parse(profile.read_bytes())
    outputs.append(str(legacy.value))
    assert "non-sensitive" in json.loads(outputs[1])["error"]
    assert all(secret not in output for output in outputs)
    state = tmp_path / "state"
    assert not any(
        secret.encode() in p.read_bytes() for p in state.rglob("*") if p.is_file()
    )


def test_worker_validation_error_is_private(tmp_path):
    from software_factory.artifacts import Run, connect
    from software_factory.execution.worker import execute

    db = connect(tmp_path)
    run = Run(tmp_path, db)
    secret = "OTHER_PRIVATE_CANARY"
    raw = (
        WEB / "verification.toml"
    ).read_bytes() + f'env={{PASSWORD="{secret}"}}\n'.encode()
    run.enqueue((WEB / "task.toml").read_bytes(), raw, b"", run_timeout_seconds=10)
    execute(run)
    db.close()
    assert secret.encode() not in (tmp_path / "tasks.sqlite3").read_bytes()
    assert run.report["status"] == "blocked"
    assert "non-sensitive" in run.report["error"]
    # The input emulates a historical queued profile. No new evidence may echo it.
    for path in run.path.glob("*"):
        if path.name != "verification.toml":
            assert secret.encode() not in path.read_bytes()


@pytest.mark.docker
def test_browser_origins(repo, tmp_path):
    (repo / "server.py").write_text("""
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        port = self.server.server_port
        if port == 8001:
            print("ForeignRequestError", flush=True)
        if self.path in ("/same", "/foreign", "/chain"):
            self.send_response(302)
            self.send_header("Location", {
                "/same": "/ok", "/chain": "/foreign",
                "/foreign": "http://127.0.0.1:8001/ok",
            }[self.path])
        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<title>ready</title>")

Thread(target=HTTPServer(("127.0.0.1", 8001), Handler).serve_forever, daemon=True).start()
HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
""")
    (tmp_path / "acceptance.py").write_text("""
def test_allowed(page):
    page.goto("http://127.0.0.1:8000/same")
    assert page.title() == "ready"

def test_redirect(page):
    page.goto("http://127.0.0.1:8000/chain")
    assert page.title() == "ready"

def test_popup(page):
    with page.expect_popup() as popup:
        page.evaluate("window.open('/chain')")
    assert popup.value.title() == "ready"

def test_navigation(page):
    page.goto("http://127.0.0.1:8001/ok")
    assert page.title() == "ready"
""")
    spec = Profile.load(WEB / "verification.toml").harness
    spec.application.start = ["python", "server.py"]
    spec.browser.baseline = None
    spec.browser.screenshots = spec.browser.tracing = "never"
    result = harness.verify(repo, spec, tmp_path, tmp_path)
    checks = result["project_checks"][0]["checks"]
    assert checks["test_allowed"] == "passed"
    assert checks["test_navigation"] != "passed"
    assert checks["test_redirect"] != "passed"
    assert checks["test_popup"] != "passed"
    assert (
        b"ForeignRequestError"
        not in (tmp_path / "evidence/application.log").read_bytes()
    )


def running_container(name):
    import time

    for _ in range(50):
        container = subprocess.run(
            ["docker", "inspect", "-f", "{{.Id}} {{.State.Running}}", name],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.split()
        if container and container[-1] == "true":
            return container[0]
        time.sleep(0.1)
    else:
        pytest.fail("Service never started")


@pytest.mark.docker
def test_dead_docker_client_cleanup(repo):
    runtime = Profile.load(WEB / "verification.toml").harness.application
    with harness.process(repo, runtime, ["sleep", "30"]) as (name, client):
        identity = running_container(name)
        client.kill()
        client.wait(timeout=5)
    try:
        assert (
            subprocess.run(
                ["docker", "inspect", identity], capture_output=True, timeout=5
            ).returncode
            != 0
        )
    finally:
        subprocess.run(["docker", "rm", "-f", identity], capture_output=True, timeout=5)


@pytest.mark.docker
def test_cleanup_ignores_wrong_owner(repo):
    runtime = Profile.load(WEB / "verification.toml").harness.application
    with harness.process(repo, runtime, ["sleep", "30"]) as (name, client):
        running_container(name)
        harness.remove_container(name, "software-factory.owner=unrelated")
        assert (
            subprocess.check_output(
                ["docker", "inspect", "-f", "{{.State.Running}}", name], timeout=5
            ).strip()
            == b"true"
        )
        assert client.poll() is None
    harness.remove_container(name, "software-factory.owner=unrelated")


@pytest.mark.parametrize("flag", ["skip-worktree", "assume-unchanged"])
@pytest.mark.docker
def test_hidden_edit_cannot_pass(repo, factory, example, flag):
    from typer.testing import CliRunner

    from software_factory.cli import app

    path = repo / "processor.py"
    path.write_text(
        json.loads((example / "fixtures/2.json").read_text())["files"][0]["content"]
    )
    commit(repo)
    git(repo, "update-index", "--" + flag, path.name)
    path.write_text("broken")
    index = git(repo, "ls-files", "-v", "-z")
    args = ["verify", "--repo", str(repo), "--verification", str(example / "data.toml")]
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["status"] == "failed" and flag in data["error"]
    assert flag in result.stderr and flag in factory(*args, code=1)
    assert git(repo, "ls-files", "-v", "-z") == index and path.read_text() == "broken"


@pytest.mark.docker
def test_sparse_checkout_absent_paths(repo, factory, tmp_path):
    (repo / "hidden").mkdir()
    (repo / "hidden/tracked").touch()
    commit(repo)
    git(repo, "sparse-checkout", "set", "visible")
    assert not (repo / "hidden/tracked").exists()
    profile = tmp_path / "check.toml"
    profile.write_text("""version=1
[harness]
capabilities=["commands"]
[[harness.commands]]
name="tracked"
image="python:3.12-slim"
command=["test","-f","hidden/tracked"]
""")
    assert "passed" in factory("verify", "--repo", repo, "--verification", profile)
    assert not (repo / "hidden/tracked").exists()


@pytest.mark.docker
def test_deleted_last_file_replays(repo, factory, tmp_path):
    path = repo / "nested/child/last"
    path.parent.mkdir(parents=True)
    path.touch()
    commit(repo)
    path.unlink()
    profile = tmp_path / "check.toml"
    profile.write_text("""version=1
[harness]
capabilities=["commands"]
[[harness.commands]]
name="removed"
image="python:3.12-slim"
command=["test","!","-d","nested"]
""")
    result = json.loads(
        factory("verify", "--repo", repo, "--verification", profile, "--json")
    )
    assert json.loads(factory("replay", result["run_id"]))["matches"]
    assert path.parent.is_dir() and not path.exists()


@pytest.mark.docker
@pytest.mark.parametrize("capability", ["data", "commands"])
def test_missing_command_blocks_and_resumes(
    factory, repo, example, tmp_path, monkeypatch, capability
):
    from software_factory.agents import ScriptedAgent

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    shutil.copy(example / "fixtures/2.json", fixtures / "1.json")
    profile = tmp_path / "profile.toml"
    profile.write_text(
        (example / "data.toml")
        .read_text()
        .replace("required = false", "required = true")
    )
    shutil.copy(example / "cases.json", tmp_path)
    execute = harness.execute

    def unavailable(root, runtime, argv, *args, **kwargs):
        if (
            isinstance(runtime, Job) == (capability == "commands")
            and (root / "processor.py").read_bytes()
            != (repo / "processor.py").read_bytes()
        ):
            argv = ["missing-fixture-executable"]
        return execute(root, runtime, argv, *args, **kwargs)

    monkeypatch.setattr(harness, "execute", unavailable)
    key = factory(
        "run",
        "--demo",
        "--task",
        example / "task.toml",
        "--repo",
        repo,
        "--fixtures",
        fixtures,
        "--verification",
        profile,
        "--max-retries",
        0,
        code=3,
    ).split()[1]
    blocked = json.loads(factory("inspect", key))
    assert blocked["attempts"] == [] and blocked["patch_sha256"]
    monkeypatch.setattr(ScriptedAgent, "propose", lambda *_: pytest.fail())
    monkeypatch.setattr(harness, "execute", execute)
    factory("resume", key)
    result = json.loads(factory("inspect", key))
    assert result["status"] == "passed" and len(result["agent_calls"]) == 1
    assert result["patch_sha256"] == blocked["patch_sha256"]


@pytest.mark.docker
def test_job_errors_are_not_startup_failures(repo, tmp_path):
    commands = [
        dict(name=str(i), image="python:3.12-slim", command=["python", "-c", code])
        for i, code in enumerate(
            ["exit(1)", "exit(125)", "exit(127)", "print('a'*300000)"]
        )
    ]
    spec = Profile(
        version=1, harness=dict(capabilities=["commands"], commands=commands)
    ).harness
    result = harness.verify(repo, spec, tmp_path, tmp_path)
    assert result["status"] == "failed"
    assert [x["exit_code"] for x in result["project_checks"]] == [1, 125, 127, 125]


@pytest.mark.docker
@pytest.mark.parametrize("profile", ["verification.toml", "data.toml"])
def test_delivery_rejects_checkout_drift(repo, example, tmp_path, factory, profile):
    (repo / ".gitattributes").write_text("processor.py text eol=crlf\n")
    commit(repo)
    before = (repo / "processor.py").read_bytes()
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    shutil.copy(example / "fixtures/2.json", fixtures / "1.json")
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--fixtures",
        fixtures,
        "--verification",
        example / profile,
        "--max-retries",
        0,
        code=3,
    ).split()[1]
    report = json.loads(factory("inspect", key))
    assert "tree mismatch" in report["error"]
    assert "manifest_sha256" not in report
    assert (repo / "processor.py").read_bytes() == before


@pytest.mark.parametrize("edit", ["normalized", "mode", "changed"])
def test_local_git_normalization(repo, example, factory, edit):
    file = repo / "notes"
    (repo / ".gitattributes").write_text("notes text eol=crlf\n")
    file.write_bytes(b"old\r\n")
    commit(repo)
    if edit == "mode":
        git(repo, "config", "core.filemode", "false")
        file.chmod(0o755)
    else:
        file.write_bytes(b"old\n" if edit == "normalized" else b"new\n")
    before = (file.read_bytes(), file.stat().st_mode, git(repo, "ls-files", "--stage"))
    result = factory(
        "verify",
        "--repo",
        repo,
        "--verification",
        example / "verification.toml",
        code=1,
    )
    assert "Git hid" in result or "tree mismatch" in result
    assert before == (
        file.read_bytes(),
        file.stat().st_mode,
        git(repo, "ls-files", "--stage"),
    )


@pytest.mark.docker
@pytest.mark.parametrize("code", [125, 126, 127, None])
def test_application_exit_classification(repo, tmp_path, code):
    spec = Profile.load(WEB / "verification.toml").harness
    spec.browser.baseline = None
    shutil.copy(WEB / "scenario.py", tmp_path / "acceptance.py")
    spec.application.start = (
        ["python", "-c", f"raise SystemExit({code})"]
        if code
        else ["missing-fixture-executable"]
    )
    if code is None:
        with pytest.raises(RuntimeError, match="Cannot start application"):
            harness.verify_candidate(
                repo, spec, tmp_path / "acceptance.py", tmp_path, spec.image
            )
    else:
        result = harness.verify_candidate(
            repo, spec, tmp_path / "acceptance.py", tmp_path, spec.image
        )
        assert result["status"] == "failed"
        assert result["project_checks"][0]["name"] == "application"


@pytest.mark.docker
def test_running_application_output_is_not_a_docker_diagnostic(repo, tmp_path):
    # The readiness connection proves Docker started this process.
    spec = Profile(
        version=1,
        harness=dict(
            capabilities=["commands"],
            application=dict(
                image="python:3.12-slim",
                start=[
                    "python",
                    "-c",
                    "import socket; s=socket.create_server(('127.0.0.1',8000)); "
                    "s.accept(); print('docker: application error'); raise SystemExit(127)",
                ],
                ready_url="http://127.0.0.1:8000",
                timeout_seconds=2,
            ),
            commands=[
                dict(
                    name="probe",
                    image="python:3.12-slim",
                    command=["true"],
                    service=True,
                )
            ],
        ),
    ).harness
    with pytest.raises(harness.ApplicationFailure, match="Application exited"):
        harness.verify(repo, spec, tmp_path, tmp_path)


def test_private_hint_validation(tmp_path):
    source = tmp_path / "test_local.py"
    source.write_text("def test_local():\n    assert 0\n")
    raw = b"test_local.py:2: AssertionError\nFAILED test_local.py::test_local - assert private\n1 failed in 0.02s\n"
    assert "test_local.py:2" in harness.pytest_hint(tmp_path, raw)
    for bad in [
        raw.replace(b"test_local.py", b"../test_local.py"),
        raw.replace(b"test_local.py", b"/test_local.py"),
        raw.replace(b":2:", b":1:"),
        raw.replace(b"::test_local", b"::test_forged"),
        raw.replace(b"::test_local", b"::test_local[private]"),
        raw.replace(b"::test_local", b"::test_local\x1b[m"),
        b"private" * 30000,
    ]:
        hint = harness.pytest_hint(tmp_path, bad)
        assert "private" not in hint and "::" not in hint and len(hint) < 120
    source.rename(tmp_path / "real.py")
    source.symlink_to("real.py")
    assert "::" not in harness.pytest_hint(tmp_path, raw)


@pytest.mark.docker
def test_diagnostic_boundaries(repo, factory, tmp_path):
    suite = repo / "test_private.py"
    suite.write_text(
        'def test_private():\n    print("access_token=" + "canary-value")\n    assert "private-amount" == "other-amount"\n'
    )
    factory("onboard", "--repo", repo, "--write")
    commit(repo)
    args = ["verify", "--repo", repo]
    text = factory(*args, code=1)
    assert "test_private.py:3" in text
    output = factory(*args, "--json", code=1)
    key = json.loads(output)["run_id"]
    replay = factory("replay", key, code=1)
    archive = tmp_path / "local.tar"
    assert "private" in factory("bundle", "create", key, "--output", archive, code=2)
    assert not archive.exists()
    external = tmp_path / "verification.toml"
    external.write_bytes((tmp_path / "state" / key / "verification.toml").read_bytes())
    independent = factory(*args, "--verification", external, code=1)
    assert "test_private" not in output + replay + independent
    for token in ("canary-value", "private-amount", "other-amount"):
        assert token not in text + output + replay + independent
        for path in (tmp_path / "state").rglob("*"):
            if path.is_file():
                assert token.encode() not in path.read_bytes()


@pytest.mark.docker
def test_provider_receives_only_check_summary(
    factory, example, repo, tmp_path, monkeypatch
):
    from software_factory.agents import ScriptedAgent

    (repo / "test_private.py").write_text(
        'def test_private():\n    assert "private-amount INV1234" == "other-amount INV5678"\n'
    )
    commit(repo)
    profile = tmp_path / "verification.toml"
    shutil.copy(example / "cases.json", tmp_path)
    profile.write_text(
        (example / "data.toml").read_text().split("[[harness.commands]]")[0]
        + """[[harness.commands]]
name = "pytest"
image = "software-factory-python:local"
command = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
"""
    )
    propose = ScriptedAgent.propose
    messages = []

    def capture(self, request, timeout):
        messages.append(request.feedback)
        return propose(self, request, timeout)

    monkeypatch.setattr(ScriptedAgent, "propose", capture)
    result = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--verification",
        profile,
        "--max-retries",
        "1",
        "--out",
        tmp_path / "private",
        code=1,
    )
    assert len(messages) == 2 and "pytest failed (exit 1)" in messages[1]
    for secret in (
        "test_private",
        "private-amount",
        "other-amount",
        "INV1234",
        "INV5678",
    ):
        assert secret not in result + messages[1]
    assert (
        len(json.loads(factory("status", "--out", tmp_path / "private", "--json"))) == 1
    )


@pytest.mark.docker
def test_assertion_reference_retention(repo, factory, tmp_path):
    (repo / "test_reference.py").write_text(
        'def test_reference():\n    assert "INV1234" == "INV5678"\n'
    )
    factory("onboard", "--repo", repo, "--write")
    commit(repo)
    args = ["verify", "--repo", repo]
    text = factory(*args, code=1)
    assert "test_reference.py:2" in text
    report = factory(*args, "--json", code=1)
    key = json.loads(report)["run_id"]
    replay = factory("replay", key, code=1)
    assert json.loads(replay)["matches"]
    state = tmp_path / "state"
    log = state / key / "attempts/001/evidence/pytest.log"
    assert b"1 failed" in log.read_bytes()
    for token in ("INV1234", "INV5678"):
        assert token not in text + report + replay
        for path in state.rglob("*"):
            if path.is_file():
                assert token.encode() not in path.read_bytes()


def test_diagnostic_record_context():
    raw = (
        b"E       assert 'F401' == 'ABC9876'\n"
        b"tests/test_x.py:8: AssertionError\n"
        b"FAILED tests/test_x.py::test_x[F401] - assert 'F401' == 'ABC9876'\n"
        b"1 failed, 2 passed, 1 skipped in 0.01s\n"
    )
    assert harness.diagnostics(raw) == b"AssertionError\n1 failed\n2 passed\n1 skipped"
    assert harness.diagnostics(b"F401 unused import\n", "ruff") == b"F401"


@pytest.mark.docker
@pytest.mark.parametrize("directory", [None, "custom", "state with spaces"])
def test_json_rerun(factory, repo, tmp_path, directory):
    config = repo / ".factory/config.toml"
    config.parent.mkdir()
    config.write_text("""version=1
[harness]
capabilities=["commands"]
[[harness.commands]]
name="python"
image="python:3.12-slim"
command=["python","--version"]
""")
    commit(repo)
    args = ["--out", str(tmp_path / directory)] if directory else []
    report = json.loads(factory("verify", "--repo", repo, "--json", *args))
    command = shlex.split(report["rerun"])
    assert command == ["factory", "replay", report["run_id"], *args]
    assert json.loads(factory(*command[1:]))["matches"]


def test_per_resolution_image_identity(monkeypatch):
    from types import SimpleNamespace

    from software_factory.harness import config

    def spec():
        return SimpleNamespace(
            runtimes=lambda: {k: SimpleNamespace(image="shared") for k in "abcd"}
        )

    calls = []

    def resolve(reference):
        calls.append(reference)
        return "immutable"

    monkeypatch.setattr(config, "image_id", resolve)
    ids = {}
    config.resolve(spec(), ids)
    assert calls == ["shared"] and ids == dict.fromkeys("abcd", "immutable")
    config.resolve(spec(), ids)
    assert calls == ["shared", "immutable"]
    ids["c"] = "stale"
    with pytest.raises(ValueError, match="Runtime image mismatch"):
        config.resolve(spec(), ids)
    assert calls[-2:] == ["immutable", "stale"]
