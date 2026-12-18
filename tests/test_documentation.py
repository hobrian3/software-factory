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
