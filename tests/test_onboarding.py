import json

import pytest

from software_factory.cli import project_checks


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
    factory("onboard", "--repo", repo, "--write", code=2)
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
