from typer.testing import CliRunner

from software_factory.cli import app


def test_skill_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cli = CliRunner()
    root = tmp_path / ".agents/skills"
    for _ in range(2):
        assert cli.invoke(app, ["skills", "install"]).exit_code == 0
    assert len(list(root.glob("factory-*/SKILL.md"))) == 6
    assert "factory-review" in cli.invoke(app, ["skills", "list"]).output
    other = root / "factory-review"
    other.unlink()
    other.mkdir()
    (other / "mine").write_text("user")
    assert cli.invoke(app, ["skills", "install"]).exit_code != 0
    cli.invoke(app, ["skills", "uninstall"])
    assert (other / "mine").read_text() == "user"
    assert not (root / "factory-run").is_symlink()
