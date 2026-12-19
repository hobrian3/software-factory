import json
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path

import pytest

from software_factory import verification
from software_factory.verification import final_image as image


def test_isolation_and_interruption(monkeypatch):
    spec = image.Profile(
        platform="linux/arm64",
        uid=10001,
        writable=["/scratch"],
        timeout_seconds=2,
        probe_id="sha256:" + "1" * 64,
        port=8080,
        path="/health",
        status=200,
        field="state",
        value="ready",
    )
    args = image.options("test", spec)
    regular = verification.container_command(Path("/app"), "other", "test", ["test"])
    for flag in regular:
        if flag.startswith(
            (
                "--pull",
                "--network",
                "--read-only",
                "--cap-drop",
                "--security-opt",
                "--cpus",
                "--memory",
                "--pids-limit",
                "--log-driver",
            )
        ):
            assert flag in args
    assert not any(
        s.startswith(("--user", "--entrypoint", "--mount", "--publish")) for s in args
    )
    names = []

    def run(*cmd, **kwargs):
        if cmd[0] == "create" or "inspect" in cmd:
            return b"id"
        raise KeyboardInterrupt

    monkeypatch.setattr(image, "docker", run)
    monkeypatch.setattr(
        image, "started", lambda _: nullcontext(({"Running": True}, None, None))
    )
    monkeypatch.setattr(
        verification, "remove_container", lambda name, label: names.append(name)
    )
    with pytest.raises(KeyboardInterrupt):
        image.launch("id", spec)
    assert len(set(names)) == 2


@pytest.mark.docker
def test_final_image(repo, factory, tmp_path, monkeypatch, request):
    example = Path("examples/final-image").resolve()
    (repo / "service.py").write_bytes((example / "service.py").read_bytes())
    development = json.loads(
        factory(
            "verify",
            "--repo",
            repo,
            "--verification",
            example / "development.toml",
            "--json",
        )
    )
    assert development["status"] == "passed"
    lab = tmp_path / "images"
    subprocess.run(
        ["sh", "examples/final-image/build.sh", lab],
        check=True,
        env=dict(os.environ, CONTROLS="exit wrong slow root"),
        capture_output=True,
    )
    profile = lab / "check.toml"
    spec = image.Profile.load(profile)
    images = {p.name: p.read_text().strip() for p in lab.iterdir() if p != profile}
    broken = images["broken"]
    args = image.options(
        "factory-fixture-" + tmp_path.parent.name + "-" + os.urandom(5).hex(), spec
    )
    reason = subprocess.run(
        [
            *args,
            "--rm",
            "--tmpfs=/scratch:rw,noexec,nosuid,nodev,size=32m,mode=0700,uid=10001",
            broken,
        ],
        capture_output=True,
        timeout=15,
    )
    assert (
        reason.returncode == 2
        and b"/root/cache" in reason.stderr
        and b"Permission denied" in reason.stderr
    )

    def run(ref, code):
        return json.loads(
            factory(
                "verify-image",
                ref,
                "--repo",
                repo,
                "--verification",
                profile,
                code=code,
            )
        )

    tag = "factory-synthetic:" + os.urandom(10).hex()
    # Removing the last tag can remove the image itself. Keep both for replay.
    for variant in ("fixed", "broken"):
        keep = tag + "-" + variant
        image.docker("tag", images[variant], keep)
        request.addfinalizer(lambda name=keep: image.docker("image", "rm", name))
    image.docker("tag", images["fixed"], tag)
    try:
        passed = run(tag, 0)
        image.docker("tag", broken, tag)
        failed = run(tag, 1)
        assert passed["image_id"] != failed["image_id"]
    finally:
        image.docker("image", "rm", tag)

    assert failed["observation"] == "permission_denied"
    assert failed["category"] == "service_exit" and failed["exit_code"] == 2
    assert json.loads(factory("inspect", passed["run_id"])) == passed
    names = []
    docker = image.docker

    def interrupt(*cmd, **kw):
        if cmd[0] in ("create", "run"):
            names.append(cmd[cmd.index("--name") + 1])
        result = docker(*cmd, **kw)
        if "--entrypoint=python" in cmd:
            raise KeyboardInterrupt
        return result

    with monkeypatch.context() as m:
        m.setattr(image, "docker", interrupt)
        with pytest.raises(KeyboardInterrupt):
            image.launch(images["fixed"], spec)
    assert len(names) == 2
    assert set(names).isdisjoint(
        image.docker("ps", "-a", "--format", "{{.Names}}").decode().splitlines()
    )
    assert passed["uid"] == 10001 and not passed["candidate_eligible"]
    assert passed["profile_sha256"] == failed["profile_sha256"]
    for case, category in [
        ("exit", "service_exit"),
        ("slow", "startup_timeout"),
        ("wrong", "readiness_mismatch"),
        ("root", "user_mismatch"),
    ]:
        result = run(images[case], 1)
        assert result["category"] == category
        if case == "exit":
            replay = json.loads(factory("replay", result["run_id"], code=1))
            assert (
                not replay["matches"]
                and replay["comparison"] == "insufficient_evidence"
            )
    original = profile.read_text()
    missing = "sha256:" + "0" * 64
    assert run(missing, 2)["category"] == "image_unavailable"
    profile.write_text(original.replace(spec.probe_id, missing))
    assert run(images["fixed"], 2)["category"] == "probe_unavailable"
    profile.write_text(original.replace(spec.platform, "linux/other"))
    assert run(images["fixed"], 2)["category"] == "unsupported_platform"
    profile.unlink()
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    for result, code in [(failed, 1), (passed, 0)]:
        replay = json.loads(factory("replay", result["run_id"], code=code))
        assert replay["matches"] and replay["replayed"]["status"] == result["status"]


def test_replay_observations(factory, repo, tmp_path, monkeypatch):
    profile = tmp_path / "image.toml"
    profile.write_text(f"""platform="linux/amd64"
uid=12345
probe_id="sha256:{"a" * 64}"
timeout_seconds=2
port=8080
path="/"
status=200
field="state"
value="ok"
""")
    result = dict(
        status="failed",
        category="service_exit",
        exit_code=1,
        platform="linux/amd64",
        image_id="sha256:" + "b" * 64,
    )
    monkeypatch.setattr(image, "check", lambda *_: result.copy())

    def record():
        return json.loads(
            factory(
                "verify-image", "bad", "--repo", repo, "--verification", profile, code=1
            )
        )["run_id"]

    def replay(key, expected):
        report = json.loads(factory("replay", key, code=1))
        assert report["matches"] == (expected == "matched")
        assert report["comparison"] == expected
        assert (
            report["replayed"]["status"] == "failed"
            and not report["candidate_eligible"]
        )

    coarse = record()
    result["observation"] = image.observation(
        b"PermissionError: Permission denied: /SECRET_MARKER"
    )
    key = record()
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    replay(key, "matched")
    replay(coarse, "insufficient_evidence")
    result["observation"] = image.observation(
        b"FileNotFoundError: No such file or directory: /SECRET_MARKER"
    )
    replay(key, "different")
    result.pop("observation")
    replay(key, "insufficient_evidence")
    assert image.observation(b"Permission denied and No such file or directory") is None
    result.update(status="blocked", category="probe_unavailable")
    assert "probe_unavailable" in factory("replay", key, code=2)
    assert b"SECRET_MARKER" not in (tmp_path / "state/tasks.sqlite3").read_bytes()


def test_ambiguous_launch_blocked():
    for error in (
        "permission denied",
        "docker.sock: permission denied",
        "mount: permission denied",
    ):
        assert (
            image.start_failure(dict(Status="created", Error=error, ExitCode=126))[
                "status"
            ]
            == "blocked"
        )


@pytest.mark.docker
def test_entrypoints_and_active_cleanup(repo, factory, tmp_path):
    probe = image.inspect("python:3.12-slim")
    profile = tmp_path / "image.toml"
    profile.write_text(f"""platform="linux/{probe["Architecture"]}"
uid=12345
probe_id="{probe["Id"]}"
timeout_seconds=30
port=8080
path="/"
status=200
field="state"
value="ok"
""")
    context = tmp_path / "context"
    context.mkdir()
    (context / "entry").write_text("#!/bin/sh\nexit 0\n")
    tag = "factory-synthetic:" + os.urandom(10).hex()
    args = ["verify-image", tag, "--verification", str(profile), "--repo", str(repo)]
    for entry, category in [
        ('"/entry"', "entrypoint_denied"),
        ('"/absent"', "entrypoint_missing"),
        ('"sleep","60"', None),
    ]:
        (context / "Dockerfile").write_text(f"""FROM python:3.12-slim
LABEL fixture={tag}
COPY --chmod=0600 entry /entry
USER 12345
ENTRYPOINT [{entry}]
""")
        image.docker(
            "build",
            "--pull=false",
            "--network=none",
            "--provenance=false",
            "-t",
            tag,
            str(context),
            timeout=60,
        )

        def services():
            return image.docker(
                "ps", "-aq", "--no-trunc", "--filter", "ancestor=" + tag
            )

        try:
            if category:
                report = json.loads(factory(*args, code=1))
                assert report["category"] == category and report["status"] == "failed"
                assert not report["candidate_eligible"]
                assert not services()
                continue
            proc = subprocess.Popen(
                [Path(sys.executable).with_name("factory"), *args],
                stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    service = services()
                    if service:
                        rows = image.docker(
                            "ps",
                            "--no-trunc",
                            "--format",
                            "{{.ID}} {{.Names}}",
                            "--filter",
                            "label=software-factory.owner",
                        ).splitlines()
                        probes = [
                            row.split()[0]
                            for row in rows
                            if row.split()[0] != service
                            and image.docker(
                                "inspect",
                                "--format",
                                "{{.HostConfig.NetworkMode}}",
                                row.split()[0],
                            )
                            == b"container:" + service
                        ]
                        if probes:
                            break
                    time.sleep(0.1)
                else:
                    pytest.fail("Active probe not observed")
            finally:
                proc.terminate()
                proc.wait(timeout=15)
            assert not services()
            assert set(probes).isdisjoint(
                image.docker("ps", "-aq", "--no-trunc").splitlines()
            )
        finally:
            image.docker("image", "rm", "--no-prune", tag)
