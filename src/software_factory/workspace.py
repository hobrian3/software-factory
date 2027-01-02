import os
import subprocess
from pathlib import Path

from .models import Proposal, Task
from .test_quality import test_path


def git(root: Path, *args: str, commit_date: str | None = None, offline=False) -> bytes:
    return subprocess.run(
        ["git", "--literal-pathspecs", *args],
        cwd=root,
        env={
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            **(
                {
                    "GIT_ALLOW_PROTOCOL": "",
                    "GIT_NO_LAZY_FETCH": "1",
                    "GIT_NO_REPLACE_OBJECTS": "1",
                }
                if offline
                else {}
            ),
            **(
                {"GIT_AUTHOR_DATE": commit_date, "GIT_COMMITTER_DATE": commit_date}
                if commit_date
                else {}
            ),
        },
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout


def base_blob(repo, parent, name, limit):
    """Read a regular file at a trusted commit. No filters, links or lazy fetch."""
    entry = git(repo, "ls-tree", "-l", parent, "--", name, offline=True).split()
    if not entry or entry[0] not in (b"100644", b"100755") or int(entry[3]) > limit:
        raise ValueError("Missing or invalid approved base file")
    return git(repo, "cat-file", "blob", entry[2].decode(), offline=True)


def revision(repo: Path, ref: str = "HEAD", *, offline=False) -> str:
    root = git(repo, "rev-parse", "--show-toplevel", offline=offline)
    if Path(root.decode().strip()).resolve() != repo:
        raise ValueError("Expected Git repository root")
    try:
        return (
            git(
                repo,
                "rev-parse",
                "--verify",
                "--end-of-options",
                ref + "^{commit}",
                offline=offline,
            )
            .decode()
            .strip()
        )
    except subprocess.CalledProcessError:
        raise ValueError("Expected an existing Git commit in this repository") from None


def snapshot(repo: Path, root: Path, base: str | None = None) -> str:
    base = base or git(repo, "rev-parse", "HEAD").decode().strip()
    git(root.parent, "clone", "--no-local", "--no-checkout", "--", str(repo), root.name)
    git(root, "checkout", "--detach", base)
    return base


def prepare_source(root: Path, mode=0o644):
    """Make the disposable tree readable by the container UID, regardless of host umask."""
    for directory, dirs, files in os.walk(root):
        if ".git" in dirs:
            dirs.remove(".git")
        Path(directory).chmod(0o755)
        for name in files:
            path = Path(directory) / name
            if not path.is_symlink() and path.is_file():
                path.chmod(mode | (0o111 if path.stat().st_mode & 0o100 else 0))


def safe_file(root: Path, name: str) -> Path:
    file = root / name
    if (
        file.resolve() != file
        or file.is_symlink()
        or (file.exists() and not file.is_file())
    ):
        raise ValueError(f"Expected a regular file without symlinks: {name}")
    return file


class ContextTooLarge(ValueError):
    """The selected source exceeds the provider context budget."""


def context(root: Path, task: Task) -> dict[str, str]:
    return sources(root, task.allowed_paths, task.context)


def source_names(paths, required=()):
    names = dict.fromkeys(["README.md", "pyproject.toml", *required, *paths])
    for name in paths:
        for parent in reversed(Path(name).parents):
            names[str(parent / "AGENTS.md")] = None
    return names


def sources(root, paths, required=()):
    names = source_names(paths, required)
    sources = {}
    remaining = 256_000
    for name in names:
        file = safe_file(root, name)
        if not file.exists() and name not in required:
            continue
        remaining -= file.stat().st_size
        if remaining < 0:
            raise ContextTooLarge("Context exceeds 256 KB")
        sources[name] = file.read_text()
    return sources


CHECK_CONFIG = {
    "pyproject.toml",
    "setup.cfg",
    "tox.ini",
    "pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    ".pytest.ini",
    "ruff.toml",
    ".ruff.toml",
    "conftest.py",
    "tests.py",
}


def protect(root, names):
    for name in names:
        if Path(name).name in CHECK_CONFIG or (
            test_path(name) and git(root, "ls-tree", "HEAD", "--", name)
        ):
            raise ValueError("Protected project check inputs")


def apply(
    root: Path, task: Task, proposal: Proposal, *, protect_checks: bool = False
) -> bytes:
    edits = {e.path: e.content for e in proposal.files}
    if (
        not edits
        or len(edits) != len(proposal.files)
        or not edits.keys() <= set(task.allowed_paths)
    ):
        raise ValueError("Expected unique edits to permitted files only")
    if sum(len(s.encode()) for s in edits.values()) > 128_000 or any(
        "\0" in s for s in edits.values()
    ):
        raise ValueError("Expected at most 128 KB of text")
    for name in edits:
        safe_file(root, name)
    if protect_checks:
        protect(root, edits)
    for name, content in edits.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
        oid = (
            git(root, "hash-object", "-w", "--no-filters", "--", name).decode().strip()
        )
        mode = "100755" if file.stat().st_mode & 0o100 else "100644"
        git(root, "update-index", "--add", "--cacheinfo", mode, oid, name)
    return git(
        root, "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv", "HEAD"
    )
