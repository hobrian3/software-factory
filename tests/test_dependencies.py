import gzip
import json
import os
import runpy
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
from contextlib import closing
from pathlib import Path

import pytest

from software_factory import dependencies as deps
from software_factory import registry
from software_factory.workspace import git

demo = runpy.run_path(str(Path(__file__).parents[1] / "examples/managed/demo.py"))


@pytest.fixture
def lab(tmp_path):
    with demo["example"](tmp_path) as values:
        yield values


def test_sources_and_locks(lab, factory):
    repo, profile, _, requests = lab
    root = repo / "frontend"
    info = json.loads(factory("onboard", "--repo", repo, "--project", "frontend"))
    assert info["package_manager"] == "npm"
    assert set(info["suggested_commands"]) == {"test", "build"}
    sources, _, _, _ = deps.settings(profile, repo)
    files = deps.project_files(repo, "frontend", "npm")
    assert len(deps.npm_plan(files, sources)) == 2
    lock = root / "package-lock.json"
    lock.rename(root / "npm-shrinkwrap.json")
    assert len(deps.npm_plan(deps.project_files(repo, "frontend", "npm"), sources)) == 2
    for path, raw in [
        (".npmrc", "registry=https://other.invalid/"),
        ("yarn.lock", ""),
        ("pnpm-lock.yaml", ""),
    ]:
        (root / path).write_text(raw)
        with pytest.raises(registry.RegistryError):
            deps.project_files(repo, "frontend", "npm")
        (root / path).unlink()
    (root / "npm-shrinkwrap.json").unlink()
    with pytest.raises(registry.RegistryError, match="exactly one"):
        deps.project_files(repo, "frontend", "npm")
    (root / "package.json").write_text('{"workspaces":["*"]}')
    with pytest.raises(registry.RegistryError, match="workspace"):
        deps.project_files(repo, "frontend", "npm")
    assert not requests


def test_before_fetch(lab, monkeypatch, factory):
    repo, profile, _, requests = lab
    monkeypatch.setattr(deps, "inspect_base", lambda *_: "unused")
    args = [
        "prepare",
        "--repo",
        repo,
        "--operator",
        profile,
        "--tool",
        "npm",
        "--project",
        "frontend",
    ]
    lock = repo / "frontend/package-lock.json"
    data = lock.read_text()
    lock.write_text(data.replace("/team/", "/public/"))
    assert "Unapproved" in factory(*args, code=2)
    lock.write_text(data.replace("127.0.0.1", "other.invalid"))
    assert "Unapproved" in factory(*args, code=2)
    lock.write_text(data.replace("1.0.0", "2.0.0"))
    assert "Stale" in factory(*args, code=2)
    lock.write_text(data)
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    assert "Offline" in factory(*args, code=2)
    assert not requests


@pytest.mark.parametrize(
    "line",
    [
        "thing",
        "--index-url https://other.invalid/",
        "-e .",
        "thing @ https://other.invalid/pkg.whl",
        "thing==1.0",
    ],
)
def test_only_locked_wheels(line):
    with pytest.raises(registry.RegistryError):
        deps.python_plan(line.encode())


def test_redacted_policy(repo, factory, tmp_path):
    path = tmp_path / "hidden-profile"
    for ca, reason in [("nonexistent", "Missing"), ("bad.pem", "Invalid PEM")]:
        (tmp_path / "bad.pem").write_text("PRIVATE_VALUE")
        path.write_text(
            f'[trust]\nca_bundle="{tmp_path / ca}"\n[python]\nindex="https://other.invalid/"'
        )
        output = factory("doctor", "--operator", path, "--repo", repo, code=2)
        assert reason in output and str(tmp_path) not in output
    path.write_text('[npm]\nregistry="https://user:PRIVATE_VALUE@other.invalid/"')
    output = factory("doctor", "--operator", path, "--repo", repo, code=2)
    assert "PRIVATE_VALUE" not in output and "other.invalid" not in output


def test_tls_and_redirect(lab, tmp_path):
    repo, path, _, requests = lab
    sources, ca, _, _ = deps.settings(path, repo)
    origin = sources["python"][0].removesuffix("simple/")
    assert registry.fetch(origin, origin + "simple/", ca) == b""
    for url, match in [
        ("redirect/", "redirect"),
        ("simple/example-dep/", "access denied"),
    ]:
        with pytest.raises(registry.RegistryError, match=match):
            registry.fetch(origin, origin + url, ca)
    with pytest.raises(registry.RegistryError, match="Package unavailable"):
        registry.fetch(
            origin, origin + "simple/unknown/", ca, token=sources["python"][1]
        )
    assert "/forbidden/" not in requests
    host = origin.replace("127.0.0.1", "localhost")
    with pytest.raises(registry.RegistryError, match="hostname"):
        registry.fetch(host, host, ca)
    other = tmp_path / "other"
    other.mkdir()
    demo["certificate"](other)
    with pytest.raises(registry.RegistryError, match="trust"):
        registry.fetch(origin, origin, (other / "ca.pem").read_bytes())


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (socket.gaierror("PRIVATE"), "DNS"),
        (TimeoutError("PRIVATE"), "timed out"),
        (OSError("Tunnel connection failed: 407 PRIVATE"), "Proxy authentication"),
    ],
)
def test_connection_failure(monkeypatch, exc, expected):
    def fail(*args, **kwargs):
        raise exc

    monkeypatch.setattr(registry.http.client.HTTPSConnection, "request", fail)
    message = registry.probe_all(
        ["https://example.invalid/"], b"", "http://user:PRIVATE@example.invalid:8080"
    )[0]
    assert expected in message and "PRIVATE" not in message


@pytest.mark.docker
def test_build_trust_is_separate(lab, monkeypatch, factory):
    repo, path, _, requests = lab
    args = ["doctor", "--repo", repo, "--operator", path]
    result = json.loads(factory(*args, code=2))
    assert not requests and set(result["operator"]["host"].values()) == {"untested"}
    with monkeypatch.context() as m:
        m.setenv("UV_OFFLINE", "1")
        assert "Offline mode" in factory(*args, "--connect", code=2)
        assert not requests
    build = deps.build

    def without_ca(tmp, base, recipe, secrets):
        return build(tmp, base, recipe, {**secrets, "ca": b""})

    monkeypatch.setattr(deps, "build", without_ca)
    info = deps.diagnose(path, repo, True)
    assert set(info["host"].values()) == {"reachable"}
    assert all("trust" in r for r in info["build_container"].values())
    assert info["docker_pull"] == "untested"


def assert_clean_image(image, markers, tmp):
    history = subprocess.check_output(["docker", "history", "--no-trunc", image])
    target = tmp / "image.tar"
    subprocess.run(["docker", "image", "save", "-o", target, image], check=True)
    with tarfile.open(target) as tar:
        manifest = json.load(tar.extractfile("manifest.json"))[0]
        for member in [manifest["Config"], *manifest["Layers"]]:
            raw = tar.extractfile(member).read()
            if raw.startswith(b"\x1f\x8b"):
                raw = gzip.decompress(raw)
            assert not any(m in raw or m in history for m in markers)
    target.unlink()


@pytest.mark.docker
def test_mixed_delivery_and_replay(factory, tmp_path, monkeypatch):
    outputs = []
    with demo["example"](tmp_path) as (repo, profile, suffix, requests):
        markers = [
            b"TEST_ONLY_",
            str(profile).encode(),
            (tmp_path / "ca.pem").read_bytes().splitlines()[2],
        ]
        for tool, cwd, kind in [
            ("pip", "backend", "pip"),
            ("uv", "backend", "python"),
            ("npm", "frontend", "npm"),
        ]:
            image = f"factory-deps:{kind}-{suffix}"
            result = factory(
                "prepare",
                "--repo",
                repo,
                "--project",
                cwd,
                "--operator",
                profile,
                "--tool",
                tool,
                "--image",
                image,
            )
            outputs.append(result)
            assert json.loads(result)["tools"][tool]
            assert_clean_image(image, markers, tmp_path)
        with closing(sqlite3.connect(tmp_path / "state/tasks.sqlite3")) as db:
            assert db.execute(
                "select tool from preparations where outcome='success' order by rowid"
            ).fetchall() == [("pip",), ("uv",), ("npm",)]
            assert db.execute(
                """SELECT count(*), count(distinct project), count(distinct repository)
                FROM observations_v1 JOIN observation_repositories_v1 USING(source)
                WHERE component LIKE 'prepare.%' AND outcome='success'"""
            ).fetchone() == (3, 2, 1)
        assert (
            "/public/one/-/pkg.tgz" in requests
            and "/team/@demo/two/-/pkg.tgz" in requests
        )
        outputs.append(
            factory("doctor", "--repo", repo, "--operator", profile, "--connect")
        )
        assert not (repo / "frontend/node_modules").exists()
    profile.unlink()
    for key in ["simple", "public", "team", "ca.pem"]:
        (tmp_path / key).unlink()
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    args = ["verify", "--repo", repo, "--json"]
    outputs.append(factory(*args))
    result = json.loads(outputs[-1])
    assert [r["status"] for r in result["attempts"][0]["project_checks"]] == [
        "passed"
    ] * 3
    key = result["run_id"]
    outputs.append(factory("replay", key))
    assert json.loads(outputs[-1])["matches"]
    assert "private" in factory(
        "bundle", "create", key, "--output", tmp_path / "export.tar", code=2
    )
    assert not (tmp_path / "export.tar").exists()
    assert not git(repo, "status", "--porcelain")
    for path in (tmp_path / "state").rglob("*"):
        if path.is_file():
            assert not any(marker in path.read_bytes() for marker in markers)
    assert not any(marker in "".join(outputs).encode() for marker in markers)
    for name, broken, index in [
        ("backend/check.py", "assert False", 0),
        ("frontend/test.js", "process.exit(1)", 1),
    ]:
        source = repo / name
        original = source.read_bytes()
        source.write_text(broken)
        checks = json.loads(factory(*args, code=1))["attempts"][0]["project_checks"]
        assert checks[index]["status"] == "failed"
        assert checks[1 - index]["status"] == "passed"
        source.write_bytes(original)
    lock = repo / "frontend/package-lock.json"
    lock.write_bytes(lock.read_bytes() + b"\n")
    assert "prepare" in factory(*args, code=2)
    lock.unlink()
    assert "package-lock" in factory(*args, code=2)
    # Delete only this test's unique images after the registries have closed.
    for kind in ("npm", "python", "pip"):
        subprocess.run(
            ["docker", "image", "rm", "--no-prune", f"factory-deps:{kind}-{suffix}"],
            check=True,
        )
    assert "Required Docker image unavailable" in factory("replay", key, code=2)


def test_missing_script(lab):
    repo, _, _, _ = lab
    from software_factory.harness.config import Harness, Job

    job = Job(
        image="factory-deps:demo",
        dependencies="npm",
        name="test",
        command=["npm", "run", "lint"],
        cwd="frontend",
    )
    with pytest.raises(registry.RegistryError, match="Missing declared"):
        deps.validate(repo, Harness(capabilities=["commands"], commands=[job]))
    with pytest.raises(ValueError, match="Choose npm run"):
        Job(
            image="factory-deps:demo",
            dependencies="npm",
            name="bad",
            command=["npm", "install"],
        )


def test_python_only_and_no_user_config(tmp_path, monkeypatch):
    repo = tmp_path / "python"
    repo.mkdir()
    (repo / "requirements.lock").write_text("demo==1 --hash=sha256:" + "0" * 64)
    path = tmp_path / "profile"
    path.write_text('[python]\nindex="https://example.invalid/simple/"')
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("HTTPS_PROXY", "http://private.invalid")
    monkeypatch.setenv("SSL_CERT_FILE", "missing")
    assert deps.settings(path, repo)[2] == ""
    monkeypatch.setattr(
        deps, "inspect_base", lambda kind, *_: {"python": "cached"}[kind]
    )
    assert deps.diagnose(path, repo, False)["base_images"] == {"python": "cached"}
    (repo / "pyproject.toml").write_text(
        '[[tool.uv.index]]\nurl="https://other.invalid"'
    )
    with pytest.raises(registry.RegistryError, match="Conflicting"):
        deps.project_files(repo, ".", "python")


def test_disallowed_wheel_destination(lab, tmp_path, monkeypatch):
    repo, profile, _, requests = lab
    sources, ca, proxy, _ = deps.settings(profile, repo)
    calls = []

    def index(base, url, *args):
        calls.append(url)
        return b'<a href="https://other.invalid/example_dep-1.0-py3-none-any.whl">wheel</a>'

    # Keep the actual URL guard and replace only the local index response.
    def first_only(base, url, *args):
        if not calls:
            return index(base, url, *args)
        return registry.fetch(base, url, *args)

    monkeypatch.setattr(deps, "fetch", first_only)
    with pytest.raises(registry.RegistryError, match="Unapproved"):
        deps.wheels(
            (repo / "backend/requirements.lock").read_bytes(),
            tmp_path,
            sources["python"],
            ca,
            proxy,
        )
    assert len(calls) == 1 and not requests


def test_machine_settings_do_not_enable_ambient_key_logging(lab, monkeypatch, tmp_path):
    repo, profile, _, _ = lab
    log = tmp_path / "tls-debug"
    monkeypatch.setenv("SSLKEYLOGFILE", str(log))
    sources, ca, _, _ = deps.settings(profile, repo)
    registry.fetch(sources["python"][0], sources["python"][0], ca)
    assert not log.exists()
    profile.write_text(
        '[trust]\nca_bundle=""\n[python]\nindex="https://example.invalid/"'
    )
    with pytest.raises(registry.RegistryError, match="CA bundle"):
        deps.settings(profile, repo)


@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("one", None),
        ("@demo/two", None),
        ("one", "version"),
        ("one", "resolved"),
        ("one", "integrity"),
    ],
)
def test_incomplete_direct_lock(lab, factory, monkeypatch, name, field):
    repo, profile, _, requests = lab
    monkeypatch.setattr(deps, "inspect_base", lambda *_: "unused")
    monkeypatch.setattr(deps, "build", lambda *a, **kw: pytest.fail("unexpected build"))
    path = repo / "frontend/package-lock.json"
    lock = json.loads(path.read_bytes())
    key = "node_modules/" + name
    if field:
        del lock["packages"][key][field]
    else:
        del lock["packages"][key]
    path.write_text(json.dumps(lock))
    before = path.read_bytes()
    try:
        result = factory(
            "prepare",
            "--repo",
            repo,
            "--operator",
            profile,
            "--project",
            "frontend",
            "--tool",
            "npm",
            code=2,
        )
    finally:
        assert requests == []
        assert path.read_bytes() == before
    assert "Incomplete npm lockfile" in result and "Regenerate" in result


@pytest.mark.parametrize(
    ("group", "optional"),
    [
        ("devDependencies", False),
        ("peerDependencies", False),
        ("peerDependencies", True),
        ("optionalDependencies", True),
    ],
)
def test_direct_lock_requirements(lab, group, optional):
    repo, profile, _, _ = lab
    files = deps.project_files(repo, "frontend", "npm")
    package, lock = map(json.loads, files.values())
    for root in (package, lock["packages"][""]):
        root[group] = {"extra": "1.0.0"}
        if group == "peerDependencies" and optional:
            root["peerDependenciesMeta"] = {"extra": {"optional": True}}
    files = {"package.json": json.dumps(package), "package-lock.json": json.dumps(lock)}
    sources, _, _, _ = deps.settings(profile, repo)
    if optional:
        assert len(deps.npm_plan(files, sources)) == 2
    else:
        with pytest.raises(registry.RegistryError, match="Incomplete npm lockfile"):
            deps.npm_plan(files, sources)


def test_private_bases_per_operation(lab, monkeypatch, tmp_path):
    repo, profile, _, requests = lab
    python = "approved.example:5000/team/python@sha256:" + "a" * 64
    node = "approved.example:5000/team/node@sha256:" + "b" * 64
    profile.write_text(
        profile.read_text()
        + f'\n[docker.base_images]\n"docker.io/library/python:3.12-slim"="{python}"\n'
    )
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(deps.base_images, "platform", lambda: "linux/amd64")
    inspected = []

    def inspect(ref):
        inspected.append(ref)
        return dict(
            Id="sha256:" + "c" * 64,
            RepoDigests=[ref],
            Os="linux",
            Architecture="amd64",
            RootFS={"Layers": ["layer"]},
        )

    monkeypatch.setattr(deps.base_images, "inspect_image", inspect)
    with pytest.raises(registry.RegistryError, match="node:22-alpine"):
        deps.diagnose(profile, repo, True)
    with pytest.raises(registry.RegistryError, match="node:22-alpine"):
        deps.prepare(profile, repo, "frontend", "npm", "factory-deps:ui")
    config = repo / ".factory/config.toml"
    original = config.read_text()
    config.write_text(original + "\n[docker.base_images]\n")
    with pytest.raises(registry.RegistryError, match="private operator"):
        deps.prepare(profile, repo, "backend", "pip", "factory-deps:test")
    config.write_text(original)
    assert not requests and not inspected
    report = deps.diagnose(profile, repo, False, {"python"})
    assert report["bases"]["python"]["digest"] == "verified"
    assert report["bases"]["python"]["builder"] == "untested"
    assert "approved.example" not in json.dumps(report)
    assert inspected == [python] and not requests
    builds = []

    def build(tmp, base, recipe, secrets, *, image):
        builds.append((base.reference, image))
        raise registry.RegistryError("stop after planning")

    monkeypatch.setattr(deps, "build", build)
    monkeypatch.setattr(deps.shutil, "which", lambda _: __file__)
    for tool in ("pip", "uv", "npm"):
        if tool == "npm":
            assert inspected == [python] * 3
            profile.write_text(profile.read_text() + f'"node:22-alpine"="{node}"\n')
        with pytest.raises(registry.RegistryError, match="stop after planning"):
            deps.prepare(
                profile,
                repo,
                "frontend" if tool == "npm" else "backend",
                tool,
                "factory-deps:" + tool,
            )
    assert builds == [
        (python, "factory-deps:pip"),
        (python, "factory-deps:uv"),
        (node, "factory-deps:npm"),
    ]


@pytest.mark.docker
def test_mapped_preparation_and_replay(lab, factory, tmp_path, monkeypatch):
    repo, profile, suffix, _ = lab
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "private"))
    pins = {}
    for kind, name in deps.BASE.items():
        pin = deps.inspect_base(kind, name).reference
        pins[name] = "docker.io/library/" + pin.removeprefix("docker.io/library/")
    mapping = "".join(f'"{k}"="{v}"\n' for k, v in pins.items())
    profile.write_text(profile.read_text() + "\n[docker.base_images]\n" + mapping)
    images = []
    try:
        for kind, tool, project in [
            ("python", "pip", "backend"),
            ("npm", "npm", "frontend"),
        ]:
            tag = f"factory-deps:{kind}-{suffix}"
            images.append(tag)
            raw = factory(
                "prepare",
                "--repo",
                repo,
                "--operator",
                profile,
                "--tool",
                tool,
                "--project",
                project,
                "--image",
                tag,
            )
            approval = pins[deps.BASE[kind]]
            assert approval not in raw
            assert json.loads(raw)["base"]["digest"] == approval.split("@")[1]
        doctor = json.loads(factory("doctor", "--repo", repo, "--operator", profile))
        assert all(
            base["digest"] == "verified"
            for base in doctor["operator"]["bases"].values()
        )
        monkeypatch.setenv("FACTORY_OFFLINE", "1")
        args = ["verify", "--repo", repo, "--json"]
        result = json.loads(factory(*args))
        digest = pins[deps.BASE["python"]].split("@")[1]
        profile.write_text(profile.read_text().replace(digest, "sha256:" + "0" * 64))
        assert "pin changed" in factory(*args, code=2)
        replay = json.loads(factory("replay", result["run_id"]))
        assert replay["matches"] and replay["replayed"]["status"] == "passed"
    finally:
        for tag in images:
            subprocess.run(
                ["docker", "image", "rm", "--no-prune", tag], capture_output=True
            )


def approve_packages(profile, directory="packages/"):
    text = profile.read_text()
    root = text.split('index = "')[1].split('simple/"')[0]
    profile.write_text(
        text.replace("[python]", f'[python]\nartifact_prefixes = ["{root}{directory}"]')
    )
    return root


@pytest.mark.docker
def test_nexus_preparation_history(tmp_path, monkeypatch):
    home = tmp_path / "history"
    monkeypatch.setenv("FACTORY_HOME", str(home))
    with demo["example"](tmp_path, nexus=True) as (repo, profile, suffix, requests):

        def prepare(tool, code):
            result = subprocess.run(
                [
                    Path(sys.executable).with_name("factory"),
                    "prepare",
                    "--repo",
                    repo,
                    "--operator",
                    profile,
                    "--project",
                    "backend",
                    "--tool",
                    tool,
                    "--image",
                    f"factory-deps:{tool}-{suffix}",
                ],
                capture_output=True,
            )
            assert result.returncode == code, result.stderr

        prepare("pip", 2)
        assert requests == ["/repository/python/simple/example-dep/"]
        cli = [Path(sys.executable).with_name("factory"), "improvements", "--json"]
        for _ in range(2):
            subprocess.run([*cli, "analyze"], check=True, capture_output=True)
        (candidate,) = json.loads(subprocess.check_output([*cli, "list"]))
        assert candidate["occurrences"] == 1
        assert candidate["category"] == "FACTORY_FEATURE_GAP"
        proposed = json.loads(
            subprocess.check_output([*cli, "propose", candidate["id"]])
        )
        assert (
            "approved hashed wheel"
            in proposed["history"][-1]["detail"]["specification"]["expected"]
        )
        approve_packages(profile)
        for tool in ("pip", "uv"):
            image = f"factory-deps:{tool}-{suffix}"
            try:
                prepare(tool, 0)
                assert requests[-1].startswith("/repository/python/packages/demo/")
            finally:
                subprocess.run(
                    ["docker", "image", "rm", "--no-prune", image], capture_output=True
                )
    with closing(
        sqlite3.connect((home / "tasks.sqlite3").as_uri() + "?mode=ro", uri=True)
    ) as db:
        assert db.execute("select count(*) from tasks").fetchone() == (0,)
        assert db.execute(
            "select tool,stage,outcome,reason from preparations order by rowid"
        ).fetchall() == [
            ("pip", "wheel_download", "blocked", "artifact_path_not_approved"),
            ("pip", "receipt", "success", "prepared"),
            ("uv", "receipt", "success", "prepared"),
        ]
        assert db.execute(
            "select count(distinct attempt_id) from preparations"
        ).fetchone() == (3,)
        rows = str(db.execute("select * from preparations").fetchall())
        for marker in ("example_dep", "TEST_ONLY_", str(repo), "https://", "127.0.0.1"):
            assert marker not in rows


def test_artifact_boundaries(tmp_path, monkeypatch):
    with demo["example"](tmp_path, nexus=True) as (repo, profile, _, requests):
        original = profile.read_text()
        root = approve_packages(profile)
        sources, ca, proxy, _ = deps.settings(profile, repo)
        source = sources["python"]
        for bad in (
            root,
            root.replace("/python/", "/other/") + "packages/",
            root.replace("127.0.0.1", "localhost") + "packages/",
            root + "packages",
            root + "%2e%2e/",
        ):
            profile.write_text(
                original.replace("[python]", f'[python]\nartifact_prefixes = ["{bad}"]')
            )
            with pytest.raises(registry.RegistryError):
                deps.settings(profile, repo)
        raw = (repo / "backend/requirements.lock").read_bytes()
        with pytest.raises(registry.RegistryError, match="hashes"):
            deps.wheels(b"example-dep==1.0", tmp_path, source, ca, proxy)
        assert not requests
        with pytest.raises(registry.RegistryError, match="mismatch"):
            deps.wheels(
                raw.split(b":")[0] + b":" + b"0" * 64, tmp_path, source, ca, proxy
            )
        requests.clear()

        def page(base, url, *args):
            if url.endswith("/example-dep/"):
                return f'<a href="{_destination}example_dep-1.0-py3-none-any.whl">wheel</a>'.encode()
            return registry.fetch(base, url, *args)

        monkeypatch.setattr(deps, "fetch", page)
        for _destination in (
            "../../packages-other/",
            "../../packages/%2e%2e/",
            "../../packages/demo%2f",
            "../../../other/packages/",
            root.replace("127.0.0.1", "localhost") + "packages/",
        ):
            with pytest.raises(registry.RegistryError):
                deps.wheels(raw, tmp_path, source, ca, proxy)
        assert not requests
        _destination = "../../packages/redirect/"
        with pytest.raises(registry.RegistryError, match="redirect"):
            deps.wheels(raw, tmp_path, source, ca, proxy)
        assert len(requests) == 1 and "/forbidden/" not in requests
        with pytest.raises(registry.RegistryError, match="private operator"):
            deps.reject_override({"python": {"artifact_prefixes": [root]}}, "python")


def test_prepare_history_isolated_and_storage_error(
    lab, factory, monkeypatch, tmp_path
):
    repo, profile, _, requests = lab
    args = (
        "prepare",
        "--repo",
        repo,
        "--operator",
        profile,
        "--project",
        "frontend",
        "--tool",
        "npm",
    )
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    for home in (tmp_path / "state", tmp_path / "other"):
        monkeypatch.setenv("FACTORY_HOME", str(home))
        assert "Offline mode" in factory(*args, code=2)
        with closing(sqlite3.connect(home / "tasks.sqlite3")) as db:
            assert db.execute(
                "select tool,outcome,reason from preparations"
            ).fetchall() == [("npm", "blocked", "offline")]
    monkeypatch.setenv("FACTORY_HOME", str(profile))
    output = factory(*args, code=2)
    assert "Offline mode" in output and "history unavailable" in output
    assert not requests


def test_failed_preparation_once(lab, factory, monkeypatch, tmp_path):
    repo, profile, _, _ = lab
    monkeypatch.setattr(deps, "inspect_base", lambda *_: None)
    monkeypatch.setattr(deps, "fetch", lambda *_: b"PRIVATE_PAYLOAD")
    assert "mismatch" in factory(
        "prepare",
        "--repo",
        repo,
        "--operator",
        profile,
        "--project",
        "frontend",
        "--tool",
        "npm",
        code=2,
    )
    with closing(sqlite3.connect(tmp_path / "state/tasks.sqlite3")) as db:
        assert db.execute(
            "select tool,stage,outcome,reason from preparations"
        ).fetchall() == [("npm", "tarball_download", "failed", "hash_mismatch")]
        assert "PRIVATE_PAYLOAD" not in str(
            db.execute("select * from preparations").fetchall()
        )


@pytest.mark.parametrize("tool", ["pip", "uv"])
def test_python_lock_before_download(lab, factory, tmp_path, monkeypatch, tool):
    # This test stops before installation. Stage a small executable even in
    # the self image, where uv is absent and the temporary filesystem is 32 MiB.
    if tool == "uv" and not shutil.which("uv"):
        monkeypatch.setenv(
            "PATH", str(Path(__file__).parent / "engine-stub"), prepend=os.pathsep
        )
    repo, profile, _, requests = lab
    monkeypatch.setattr(deps, "inspect_base", lambda *_: None)
    args = (
        "prepare",
        "--repo",
        repo,
        "--operator",
        profile,
        "--project",
        "backend",
        "--tool",
        tool,
    )
    lock = repo / "backend/requirements.lock"
    valid = lock.read_bytes()
    lock.write_text("example-dep==1.0\n")
    assert "SHA-256" in factory(*args, code=2)
    assert not requests
    lock.write_bytes(valid)
    (tmp_path / "simple").write_text("SYNTHETIC_DENIED")
    assert "access denied" in factory(*args, code=2)
    assert requests == ["/simple/example-dep/"]
    with closing(
        sqlite3.connect(
            (tmp_path / "state/tasks.sqlite3").as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (0,)
        assert db.execute(
            "SELECT tool,stage,outcome,reason FROM preparations ORDER BY rowid"
        ).fetchall() == [
            (tool, "lock", "blocked", "lock_rejected"),
            (tool, "wheel_download", "blocked", "wheel_download_rejected"),
        ]
