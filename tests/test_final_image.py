import json
import os
import subprocess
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
        if "--detach" in cmd or "inspect" in cmd:
            return b"id"
        raise KeyboardInterrupt

    monkeypatch.setattr(image, "docker", run)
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

    assert failed["category"] == "service_exit" and failed["exit_code"] == 2
    assert json.loads(factory("inspect", passed["run_id"])) == passed
    names = []
    docker = image.docker

    def interrupt(*cmd, **kw):
        if cmd[0] == "run":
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
        assert run(images[case], 1)["category"] == category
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
