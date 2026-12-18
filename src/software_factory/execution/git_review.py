"""Build advisory inputs from immutable Git objects or the verification overlay."""

import hashlib
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import replay, workspace
from ..agents.reviewer import ReviewInput
from ..harness.local import overlay
from ..replay.bundle import safe_name, scan
from ..workspace import git


def resolve(repo, ref):
    try:
        if not ref or ref.startswith("-"):
            raise ValueError("Expected a Git ref or commit ID")
        git(repo, "check-ref-format", "--allow-onelevel", ref)
        symbolic = git(
            repo,
            "-c",
            "core.warnAmbiguousRefs=true",
            "rev-parse",
            "--verify",
            "--symbolic-full-name",
            "--end-of-options",
            ref,
        ).strip()
        if re.fullmatch("[a-fA-F0-9]{4,64}", ref):
            matches = git(repo, "rev-parse", "--disambiguate=" + ref).splitlines()
            if matches and (symbolic or len(matches) != 1):
                raise ValueError("Ambiguous Git revision")
            if matches:
                ref = matches[0].decode()
            elif not symbolic:
                raise ValueError("Unknown or ambiguous Git ref")
        elif not symbolic:
            raise ValueError("Unknown or ambiguous Git ref")
        return (
            git(
                repo,
                "--no-replace-objects",
                "rev-parse",
                "--verify",
                "--end-of-options",
                ref + "^{commit}",
            )
            .decode()
            .strip()
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(
            "Unknown or invalid Git ref. Supply a branch, tag or commit ID."
        ) from exc


def checkout(repo, root, commit):
    # Borrow objects only. No target hooks, filters, refs, index or local attributes.
    objects = git(
        repo, "rev-parse", "--path-format=absolute", "--git-path", "objects"
    ).removesuffix(b"\n")
    if b"\n" in objects or objects.startswith(b'"'):
        raise ValueError("Unsupported Git object path")
    fmt = git(repo, "rev-parse", "--show-object-format").decode().strip()
    git(root.parent, "init", "--object-format=" + fmt, root.name)
    (root / ".git/objects/info/alternates").write_bytes(objects + b"\n")
    git(root, "checkout", "--detach", commit)


def prepare_git(repo, base, head):
    settings = git(repo, "config", "--name-only", "--list").lower().splitlines()
    if any(
        key.startswith(b"remote.")
        and key.endswith(b".promisor")
        or key == b"extensions.partialclone"
        for key in settings
    ):
        raise ValueError("Review requires a complete local object store")
    working = base is None
    monitor = working and b"core.fsmonitor" in settings
    if monitor:
        try:
            monitor = (
                git(repo, "config", "--bool", "core.fsmonitor").strip() != b"false"
            )
        except subprocess.CalledProcessError:
            # A hook command is not a Git boolean. Never run it.
            monitor = True
    if working and (monitor or any(key.startswith(b"filter.") for key in settings)):
        raise ValueError(
            "Use a checkout without external Git filters or filesystem monitors"
        )
    base = resolve(repo, "HEAD" if working else base)
    scope = dict(scope="working-tree" if working else "branch", base_commit=base)
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "source"
        checkout(repo, root, base)
        if working:
            if git(repo, "ls-files", "-u"):
                raise ValueError("Resolve index conflicts before review")
            patch = overlay(repo, root, base)
            workspace.prepare_source(root)
            candidate = replay.tree_hash(root)
            saved = Path(tmp) / "change.patch"
            saved.write_bytes(patch)
            original = Path(tmp) / "original"
            checkout(repo, original, base)
            paths = git(
                root, "diff", "--cached", "--no-renames", "--name-only", "-z", base
            )
            scope.update(candidate_sha256=candidate)
        else:
            head = resolve(repo, head)
            try:
                bases = (
                    git(root, "merge-base", "--all", base, head).decode().splitlines()
                )
            except subprocess.CalledProcessError as exc:
                raise ValueError("No common merge base in local history") from exc
            if len(bases) != 1:
                raise ValueError("Expected exactly one merge base")
            start = bases[0]
            scope.update(head_commit=head, merge_base=start)
            args = ("diff", "--no-renames", "--no-ext-diff", "--no-textconv")
            paths = git(root, *args, "--name-only", "-z", start, head)
            patch = git(root, *args, "--binary", start, head)
            original = Path(tmp) / "original"
            checkout(repo, original, start)
            git(root, "checkout", "--detach", head)
        files = paths.decode().split("\0")[:-1]
        for name in files:
            safe_name(name)
        scan(patch)
        scope.update(files=files, patch_sha256=hashlib.sha256(patch).hexdigest())
        if len(patch) > 256000:
            return scope, None, "context_too_large"
        try:
            before = workspace.sources(original, files)
            if working:
                replay.apply_checked(original, saved, candidate, 0o644)
            if not patch:
                raise ValueError("No changes to review")
            after = workspace.sources(root, files)
            for text in (*before.values(), *after.values()):
                scan(text.encode())
                if "\0" in text:
                    return scope, None, "binary_context"
            request = ReviewInput(
                task=None,
                base_commit=scope.get("merge_base", base),
                patch_sha256=scope["patch_sha256"],
                diff=patch.decode(),
                original=before,
                candidate=after,
                verification={"status": "unverified"},
            )
        except workspace.ContextTooLarge:
            return scope, None, "context_too_large"
        except UnicodeError:
            return scope, None, "binary_context"
        return scope, request, None
