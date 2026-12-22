import json
from pathlib import Path

import pytest

from software_factory.cli import project_checks
from software_factory.workspace import git


def commit(repo, message):
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        message,
    )


def test_discovery(factory, repo):
    (repo / "pyproject.toml").write_text(
        '[project]\nrequires-python=">=3.12"\ndependencies=["demo @ https://secret@example.com/pkg"]\n[tool.ruff]\n'
    )
    (repo / "uv.lock").touch()
    (repo / "tests").mkdir()
    (repo / "tests/test_demo.py").write_text("raise AssertionError()")
    ci = repo / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text("- run: pytest && echo SECRET\n")
    details = json.loads(factory("onboard", "--repo", repo))
    assert "secret" not in json.dumps(details).lower()
    assert details["package_manager"] == "uv"
    assert set(details["commands"]) == {"pytest", "ruff-check", "ruff-format"}
    assert not (repo / ".factory").exists()
    factory("onboard", "--repo", repo, "--write")
    assert "File exists" in factory("onboard", "--repo", repo, "--write", code=2)
    assert set(project_checks(repo)) == set(details["commands"])


@pytest.mark.parametrize(
    "text",
    [
        'checks=["pytest; echo bad"]',
        'checks=["pytest","pytest"]',
        'checks=["pytest"]\nimage="override"',
    ],
)
def test_untrusted_config(repo, text):
    (repo / ".factory").mkdir()
    (repo / ".factory/config.toml").write_text(text)
    with pytest.raises(ValueError):
        project_checks(repo)


def test_check_pinning(factory, repo, example, tmp_path):
    config = repo / ".factory/config.toml"
    config.parent.mkdir()
    config.write_text('checks=["pytest"]')
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        example / "task.toml",
        "--queue-only",
        "--project-checks",
    ).split()[1]
    config.write_text("checks=[]")
    from software_factory.models import Verification

    spec = Verification.load(tmp_path / "state" / key / "verification.toml")
    assert spec.checks[0].name == "pytest" and spec.command == [
        "python",
        "-B",
        "processor.py",
    ]


def test_discovery_skips_secrets_and_symlinks(factory, repo, tmp_path):
    (repo / ".env.example").write_text("SAMPLE_KEY=HIDDEN\n")
    (repo / "requirements.txt").write_text(
        "pytest==8\n--extra-index-url https://HIDDEN\n"
    )
    (repo / "pyproject.toml").symlink_to(tmp_path / "secret")
    (tmp_path / "secret").write_text("broken")
    info = json.loads(factory("onboard", "--repo", repo))
    assert (
        info["environment_keys"] == ["SAMPLE_KEY"] and "pytest" in info["dependencies"]
    )
    assert "HIDDEN" not in json.dumps(info)


def test_unittest_ci(factory, repo):
    path = repo / ".github/workflows/test.yml"
    path.parent.mkdir(parents=True)
    path.write_text("run: coverage run -m unittest && echo untrusted")
    assert json.loads(factory("onboard", "--repo", repo))["commands"] == {
        "unittest": ["python", "-m", "unittest"]
    }


def test_doctor_docker_unavailable(factory, repo, monkeypatch):
    def unavailable(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr("subprocess.check_output", unavailable)
    data = json.loads(factory("doctor", "--repo", repo, code=2))
    assert data["docker"] == "unavailable" and not data["environment_ready"]
    assert not data["verification_ready"] and data["configuration"] == "missing"
    assert "docker info" in str(data["issues"])


@pytest.mark.parametrize(
    ("engine", "ready"),
    [("linux 1", True), ("linux 2", True), ("linux 3", False), ("linux", False)],
)
def test_doctor_cgroups(factory, repo, example, monkeypatch, engine, ready):
    def docker(args, **kwargs):
        return engine if args[:2] == ["docker", "info"] else "sha256:" + "a" * 64

    monkeypatch.setattr("subprocess.check_output", docker)
    args = ["doctor", "--repo", repo, "--verification", example / "data.toml"]
    data = json.loads(factory(*args, code=0 if ready else 2))
    assert data["environment_ready"] is ready
    assert data["verification_ready"] is ready
    if not ready:
        assert data["docker"] == "unsupported"
        assert "cgroup v1 or v2" in str(data["issues"])


@pytest.mark.parametrize("version", ["1", "2"])
def test_missing_docker_limits(factory, repo, example, monkeypatch, version):
    def limited(args, **kwargs):
        assert args[:2] == ["docker", "info"]
        return f"linux {version} limited"

    monkeypatch.setattr("subprocess.check_output", limited)
    args = ["--repo", repo, "--verification", example / "data.toml"]
    data = json.loads(factory("doctor", *args, code=2))
    assert data["docker"] == "unsupported" and not data["verification_ready"]
    assert "CPU quotas" in factory("verify", *args, code=2)


def test_doctor_empty_or_invalid_configuration(factory, repo, monkeypatch):
    monkeypatch.setattr("subprocess.check_output", lambda *a, **kw: "linux 2")
    info = json.loads(factory("onboard", "--repo", repo, "--write"))
    assert "No checks" in str(info["limitations"])
    config = repo / ".factory/config.toml"
    for text, message in [
        (config.read_text(), "No checks configured"),
        ('version=1\n[harness]\ncapabilities=["mobile"]', "commands"),
    ]:
        config.write_text(text)
        commit(repo, "config")
        data = json.loads(factory("doctor", "--repo", repo, code=2))
        assert data["environment_ready"] and not data["verification_ready"]
        assert data["configuration"] == "invalid" and message in str(data["issues"])
        assert message in factory("verify", "--repo", repo, code=2)


@pytest.mark.docker
def test_first_project(tmp_path, factory):
    """Exercise the getting-started steps without evaluating Markdown or target code on the host."""
    repo = tmp_path / "shipping"
    repo.mkdir()
    git(repo, "init")

    shipping = repo / "shipping.py"
    shipping.write_text("def fee(total):\n    return 0 if total >= 50 else 5\n")
    (repo / "test_shipping.py").write_text(
        "from shipping import fee\n\ndef test_threshold():\n    assert fee(49) == 5\n    assert fee(50) == 0\n"
    )
    commit(repo, "Shipping baseline")
    args = ["--repo", repo]
    missing = json.loads(factory("doctor", *args, code=2))
    assert missing["environment_ready"] and missing["configuration"] == "missing"
    assert "onboard" in str(missing["issues"])
    assert "Missing verification profile" in factory("verify", *args, code=2)
    preview = json.loads(factory("onboard", *args))
    assert preview["suggested_checks"] == ["pytest"] and not preview["configured"]
    created = json.loads(factory("onboard", *args, "--write"))
    assert created["configured"] and "commit" in created["next_step"]
    assert (repo / ".factory/config.toml").read_text() == 'checks = ["pytest"]\n'
    assert (
        json.loads(factory("doctor", *args, code=2))["configuration"] == "uncommitted"
    )
    commit(repo, "Add reviewed verification settings")
    ready = json.loads(factory("doctor", *args))
    assert ready["verification_ready"] and ready["configuration"] == "committed"
    assert ready["images"]["pytest"].startswith("sha256:")
    assert "development passed" in factory("verify", *args)
    shipping.write_text("def fee(total):\n    return 0 if total > 50 else 5\n")
    failure = factory("verify", *args, code=1)
    assert "development failed" in failure
    hint = "test_shipping.py::test_threshold at test_shipping.py:5 — assertion failed (values hidden) · 1 failed, 0 passed"
    assert hint in failure
    assert hint in (Path(__file__).parents[1] / "docs/getting-started.md").read_text()
    shipping.write_text("def fee(total):\n    return 5 if total < 50 else 0\n")
    result = json.loads(factory("verify", *args, "--json"))
    assert result["status"] == "passed"
    key = result["run_id"]
    assert json.loads(factory("inspect", key))["status"] == "passed"
    assert "+    return 5 if total < 50 else 0" in factory("diff", key)
    assert json.loads(factory("replay", key))["matches"]
    assert git(repo, "status", "--porcelain") == b" M shipping.py\n"


def test_doctor_runtime_issues(factory, repo, example, monkeypatch):
    def docker(args, **kwargs):
        if args[:2] == ["docker", "info"]:
            return "linux 2"
        raise FileNotFoundError()

    args = ["doctor", "--repo", repo, "--verification", example / "data.toml"]
    monkeypatch.setattr("subprocess.check_output", docker)
    result = json.loads(factory(*args, code=2))
    assert result["configuration"] == "external"
    assert result["environment_ready"] and not result["verification_ready"]
    assert "python:3.12-slim" in result["issues"][0]
    monkeypatch.setattr("subprocess.check_output", lambda *a, **kw: "windows 1")
    result = json.loads(factory(*args, code=2))
    assert result["docker"] == "unsupported" and not result["environment_ready"]
    assert "Linux" in result["issues"][0]


@pytest.mark.docker
def test_external_shipping_checks(factory, tmp_path, repo):
    profile = tmp_path / "verification.toml"
    profile.write_text("""version = 1
[harness]
capabilities = ["data"]
[harness.data]
image = "python:3.12-slim"
cases = "cases.json"
command = ["python", "-B", "-c", "import json, sys; from shipping import fee; print(fee(json.load(sys.stdin)))"]
""")
    (tmp_path / "cases.json").write_text(
        '[{"input":49,"expected":5},{"input":50,"expected":0}]'
    )
    (repo / "shipping.py").write_text(
        "def fee(total):\n    return 5 if total < 50 else 0\n"
    )
    args = ["--repo", repo, "--verification", profile]
    assert json.loads(factory("doctor", *args))["configuration"] == "external"
    assert "independent passed" in factory("verify", *args)


@pytest.mark.docker
def test_billing_diagnosis(factory, repo, tmp_path):
    import re

    module = repo / "billing.py"
    baseline = "def invoice(quantity):\n    return quantity * (90 if quantity >= 10 else 100)\n"
    module.write_text(baseline)
    (repo / "test_billing.py").write_text(
        """from billing import invoice


def test_regular_price():
    assert invoice(9) == 900


def test_bulk_discount():
    assert invoice(10) == 900
"""
    )
    factory("onboard", "--repo", repo, "--write")
    commit(repo, "Billing")
    out = tmp_path / "private runs"
    args = ["verify", "--repo", repo, "--out", out]
    assert "development passed" in factory(*args)
    module.write_text(baseline.replace(">=", ">"))
    failure = factory(*args, code=1)
    assert failure.count("pytest failed (exit 1)") == 1
    assert "test_billing.py::test_bulk_discount at test_billing.py:9" in failure
    assert "assertion failed (values hidden) · 1 failed, 1 passed" in failure
    assert "1000 == 900" not in failure
    key = re.search(r"factory inspect ([a-f0-9]{32})", failure)[1]
    assert f"factory replay {key} --out '{out}'" in failure
    report = factory("inspect", key, "--out", out)
    assert "test_bulk_discount" not in report
    assert json.loads(report)["attempts"][0]["feedback"] == "pytest failed (exit 1)"
    assert "> 10" in factory("diff", key, "--out", out)
    module.write_text(baseline)
    assert "development passed" in factory(*args)
    replay = json.loads(factory("replay", key, "--out", out, code=1))
    assert replay["matches"] and replay["replayed"]["status"] == "failed"


@pytest.mark.docker
def test_src_layout_dependencies(factory, tmp_path, example):
    import shutil

    repo = shutil.copytree(example.parent / "invoices", tmp_path / "invoices")
    git(repo, "init")
    commit(repo, "Locked image")
    args = ["--repo", repo]
    assert json.loads(factory("doctor", *args))["verification_ready"]
    assert "development passed" in factory("verify", *args)
    config = repo / ".factory/config.toml"
    config.write_text('checks = ["pytest"]\n')
    commit(repo, "Omit humanize")
    ready = json.loads(factory("doctor", *args))
    assert ready["verification_ready"] and "application dependencies" in ready["scope"]
    assert "Import failure" in factory("verify", *args, code=1)


@pytest.mark.docker
def test_parameterized_billing_diagnosis(factory, tmp_path):
    repo = tmp_path / "billing"
    package = repo / "src/billing"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (repo / "tests").mkdir()
    git(repo, "init")
    (repo / "pyproject.toml").write_text("""[project]
name = "billing"
version = "1.0.0"
requires-python = ">=3.12"

[tool.pytest.ini_options]
pythonpath = ["src"]
""")
    module = package / "pricing.py"
    module.write_text("""def invoice_cents(unit_cents: int, quantity: int) -> int:
    if min(unit_cents, quantity) < 0:
        raise ValueError("negative input")
    subtotal = unit_cents * quantity
    return subtotal * 90 // 100 if quantity >= 10 else subtotal
""")
    (repo / "tests/test_pricing.py").write_text("""import pytest

from billing.pricing import invoice_cents


@pytest.mark.parametrize("quantity, expected", [(0, 0), (9, 900), (10, 900), (11, 990)])
def test_bulk_discount(quantity, expected):
    assert invoice_cents(100, quantity) == expected


def test_negative():
    with pytest.raises(ValueError):
        invoice_cents(100, -1)
""")
    commit(repo, "Billing baseline")
    factory("onboard", "--repo", repo, "--write")
    commit(repo, "Billing checks")
    args = ["verify", "--repo", repo]
    assert "development passed" in factory(*args)
    module.write_text(module.read_text().replace(">= 10", "> 10"))
    failure = factory(*args, code=1)
    assert (
        "tests/test_pricing.py::test_bulk_discount at tests/test_pricing.py:8"
        " — assertion failed (values hidden) · 1 failed, 4 passed" in failure
    )
    assert "10-900" not in failure and "1000 == 900" not in failure
