"""Check local links and CLI references without executing Markdown as shell input."""

import re
from pathlib import Path

from typer.main import get_command

from software_factory.cli import app

ROOT = Path(__file__).resolve().parents[1]
GUIDES = [
    path
    for pattern in (
        "*.md",
        "docs/*.md",
        "benchmarks/*.md",
        "scripts/offline/*.md",
        "examples/*/*.md",
        ".agents/skills/*/SKILL.md",
        ".github/releases/*.md",
    )
    for path in ROOT.glob(pattern)
]


def test_local_links():
    for guide in GUIDES:
        for link in re.findall(r"\]\(([^)\s]+)\)", guide.read_text()):
            if "://" in link:
                continue
            name, _, anchor = link.partition("#")
            target = guide.parent / name if name else guide
            assert target.is_file(), (guide, link)
            if anchor:
                headings = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
                assert anchor in {
                    re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                    for h in headings
                }, (guide, link)


def test_factory_command_examples():
    cli = get_command(app)
    for guide in GUIDES:
        text = guide.read_text().replace("\\\n", " ")
        for example in re.findall(r"(?:^|`|\$\()factory ([^\n`|]+)", text, re.M):
            words = example.split()
            command = cli
            while (
                hasattr(command, "commands") and words and not words[0].startswith("-")
            ):
                name = words.pop(0)
                assert name in command.commands, (guide, example)
                command = command.commands[name]
            options = {"--help"} | {
                opt
                for param in command.params
                for opt in param.opts + param.secondary_opts
            }
            assert set(re.findall(r"--[a-z][a-z0-9-]*", example)) <= options, (
                guide,
                example,
            )


def test_published_installation_and_profile_links():
    reference = (ROOT / "docs/reference.md").read_text()
    published = reference.split("### Published v0.6.0 installer")[1].split("### ")[0]
    base = "https://github.com/hobrian3/software-factory/releases/download/v0.6.0/"
    archive = "software-factory-0.6.0-offline-macos-arm64.tar.gz"
    assert base + archive in published and f"archive={archive}" in published
    assert base + "SHA256SUMS" in published
    assert (
        "uv tool install " + base + "software_factory-0.6.0-py3-none-any.whl"
        in published
    )
    assert "\n./install.sh\n" in published and "./install.sh --" not in published
    for profile in ("events/data.toml", "annotations/verification.toml"):
        assert f"](../examples/{profile})" in reference


def test_documented_example_files():
    for guide in GUIDES:
        for path in re.findall(r"(?<![\w/])examples/[\w./-]+", guide.read_text()):
            if "/.demo" not in path:
                assert (ROOT / path.rstrip(".")).exists(), (guide, path)


def test_reusable_demo(tmp_path):
    import shutil
    import subprocess

    for name in ("events", "annotations"):
        base = ROOT / "examples" / name
        sample = tmp_path / name
        shutil.copytree(base / "repo", sample / "repo")
        setup = sample / "setup.sh"
        shutil.copy(base / "setup.sh", setup)
        subprocess.run(["sh", setup], check=True)
        subprocess.run(["sh", setup], check=True)
        demo = sample / ".demo"
        edit = demo / "untracked"
        edit.write_text("local work")
        assert subprocess.run(["sh", setup]).returncode == 1
        assert edit.read_text() == "local work"
        demo.rename(sample / "original")
        demo.symlink_to("original")
        assert subprocess.run(["sh", setup]).returncode == 1


def test_install_choices_and_offline_transfer():
    readme = (ROOT / "README.md").read_text()
    assert "docs/reference.md#offline-installation" in readme
    reference = (ROOT / "docs/reference.md").read_text()
    current = reference.split("## Offline installation")[1].split(
        "### Published v0.6.0 installer"
    )[0]
    for target in ("linux-amd64", "macos-arm64"):
        assert f"software-factory-0.11.2-offline-{target}.tar.gz" in current
    assert "/releases/tag/v0.11.2" in current
    assert "SHA256SUMS" in current
    procedure = reference.split("## Offline verification")[1].split(
        "## Offline installation"
    )[0]
    steps = [
        "sh examples/python/build-image.sh",
        "sh examples/invoices/build-image.sh",
        "docker image save",
        "sha256sum check-images.tar >",
        "sha256sum -c check-images.tar.sha256 && docker image load",
        "factory doctor --repo .",
        "factory verify --repo .",
    ]
    positions = [procedure.index(step) for step in steps]
    assert positions == sorted(positions)
    assert (
        "python:3.12-slim software-factory-python:local invoices-check:local"
        in procedure
    )
    assert 'factory status --out "$state"' in reference


def public_paths(group, prefix=""):
    for name, command in getattr(group, "commands", {}).items():
        if not command.hidden:
            yield prefix + name
            yield from public_paths(command, prefix + name + " ")


def documented(index):
    paths = set()
    for row in index.strip().splitlines():
        parent, *commands = row.split()
        if parent != ".":
            paths.add(parent)
        paths.update(
            name if parent == "." else parent + " " + name for name in commands
        )
    return paths


def test_public_index():

    cli = get_command(app)
    text = (ROOT / "docs/reference.md").read_text().split("### Public command index")[1]
    index = text.split("```text")[1].split("```")[0]
    assert set(public_paths(cli)) == documented(index)
    cli.add_command(cli.commands["verify"], "unlisted")
    assert set(public_paths(cli)) - documented(index) == {"unlisted"}
    assert set(public_paths(cli)) == documented(index.strip() + "\n. unlisted")


def test_issue_role_guide():
    import tomllib

    from software_factory.agents.roles import ROLES
    from software_factory.issue_delivery import Grant

    guide = (
        (ROOT / "docs/reference.md")
        .read_text()
        .split("### Local issue review with Pi")[1]
    )
    for name, roles in ROLES.items():
        assert f"| {name} | {', '.join(roles)} |" in guide
    fragment = tomllib.loads(guide.split("```toml")[1].split("```")[0])
    parsed = Grant(
        host="github.com",
        target="a/b",
        repository_id=1,
        base="trunk",
        checkout="example",
        state="state",
        verification="checks",
        allowed_paths=["sample.py"],
        acceptance_criteria=["correct"],
        **fragment,
    )
    assert parsed.agents.reviewer.profile == "plain"
