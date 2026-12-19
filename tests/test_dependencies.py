import gzip
import json
import runpy
import socket
import subprocess
import tarfile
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
    sources, _, _ = deps.settings(profile, repo)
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
    monkeypatch.setattr(deps, "inspect_base", lambda _: "unused")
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
    sources, ca, _ = deps.settings(path, repo)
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
    monkeypatch.setattr(deps, "inspect_base", lambda kind: {"python": "cached"}[kind])
    assert deps.diagnose(path, repo, False)["base_images"] == {"python": "cached"}
    (repo / "pyproject.toml").write_text(
        '[[tool.uv.index]]\nurl="https://other.invalid"'
    )
    with pytest.raises(registry.RegistryError, match="Conflicting"):
        deps.project_files(repo, ".", "python")


def test_disallowed_wheel_destination(lab, tmp_path, monkeypatch):
    repo, profile, _, requests = lab
    sources, ca, proxy = deps.settings(profile, repo)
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
    sources, ca, _ = deps.settings(profile, repo)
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
    monkeypatch.setattr(deps, "inspect_base", lambda _: "unused")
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
    sources, _, _ = deps.settings(profile, repo)
    if optional:
        assert len(deps.npm_plan(files, sources)) == 2
    else:
        with pytest.raises(registry.RegistryError, match="Incomplete npm lockfile"):
            deps.npm_plan(files, sources)
