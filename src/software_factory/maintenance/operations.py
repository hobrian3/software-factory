"""Exact single-file edits, derived from immutable source rather than model patches."""

import ast
import hashlib
import re
import unicodedata
from io import StringIO
from pathlib import Path
from typing import Literal

from pydantic import Field

from .. import workspace
from ..models import Model, Text
from . import rules


class Removal(Model):
    name: Text
    reason: Text
    retained: Text | None = None
    withdrawn: Text | None = None


class Plan(Model):
    branch: Text
    path: Text
    operation: Literal[
        "retire", "helper", "import", "simplify", "consolidate", "guide", "delete"
    ]
    reason: Text
    preserve: Text
    risk: Text
    symbol: Text | None = None
    removals: list[Removal] = Field(default_factory=list, max_length=20)
    obsolete: list[Text] = Field(default_factory=list, max_length=12)
    duplicate: list[Text] = Field(default_factory=list, max_length=12)
    links: dict[Text, Text] = {}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def node_text(lines, node):
    return "".join(lines[node.lineno - 1 : node.end_lineno])


def retire(plan, text):
    lines = StringIO(text).readlines()
    functions = {}
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        require(
            isinstance(node, ast.FunctionDef)
            and node.name.startswith("test_")
            and node.name not in functions
            and not node.decorator_list
            and not node.args.args
            and not node.args.kwonlyargs
            and not node.args.posonlyargs
            and not node.args.vararg
            and not node.args.kwarg
            and not node.returns
            and any(isinstance(n, ast.Assert) for n in node.body),
            "Only standalone undecorated, assertion-bearing pytest functions are supported",
        )
        require(
            all(
                not isinstance(n, (ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal))
                for n in ast.walk(node)
            ),
            "Unsupported dynamic test",
        )
        functions[node.name] = node
    selected = {r.name for r in plan.removals}
    require(
        selected
        and len(selected) == len(plan.removals)
        and selected <= functions.keys(),
        "Select unique existing functions",
    )
    ids = []
    for r in plan.removals:
        node = functions[r.name]
        require(
            bool(r.retained) != bool(r.withdrawn),
            "Cite a withdrawn requirement or surviving test",
        )
        if r.retained:
            require(
                all(
                    isinstance(statement, ast.Assert)
                    and not isinstance(statement.test, ast.Constant)
                    and not any(
                        isinstance(x, (ast.Await, ast.NamedExpr, ast.Yield))
                        for x in ast.walk(statement)
                    )
                    for statement in node.body
                ),
                "Duplicate equivalence requires plain behavioral assertions",
            )
            survivor = functions.get(r.retained)
            require(
                survivor
                and r.retained not in selected
                and ast.dump(ast.Module(node.body, []))
                == ast.dump(ast.Module(survivor.body, [])),
                "Surviving test must have identical statements",
            )
        identity = plan.path + "::" + r.name
        ids.append(
            dict(
                id=identity,
                sha256=sha(node_text(lines, node).encode()),
                retained=r.retained,
                withdrawn=r.withdrawn,
                reason=r.reason,
            )
        )
        for i in range(node.lineno - 1, node.end_lineno):
            lines[i] = ""
    tree.body = [
        n
        for n in tree.body
        if not isinstance(n, ast.FunctionDef) or n.name not in selected
    ]
    result = "".join(lines)
    require(ast.dump(ast.parse(result)) == ast.dump(tree), "Survivor changed")
    return result, ids


def code(plan, text, files):
    tree = ast.parse(text)
    lines = StringIO(text).readlines()
    name = plan.symbol
    require(
        name
        and name.isidentifier()
        and name.startswith("_")
        and not name.startswith("__"),
        "Expected one private symbol",
    )
    nodes = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef)
        and n.name == name
        and not n.decorator_list
        and not n.args.defaults
        and not n.args.kwonlyargs
        and not n.returns
        and not n.type_params
        and not n.args.vararg
        and not n.args.kwarg
        and not any(a.annotation for a in n.args.args + n.args.posonlyargs)
    ]
    if plan.operation == "import":
        nodes = [
            n
            for n in tree.body
            if isinstance(n, ast.Import)
            and len(n.names) == 1
            and n.names[0].asname == name
            and n.names[0].name in {"math", "json", "re", "itertools", "collections"}
        ]
    require(len(nodes) == 1, "Unknown, registered or unsupported private symbol")
    node = nodes[0]
    require(
        node.col_offset == 0
        and node.end_col_offset
        == len(lines[node.end_lineno - 1].rstrip("\r\n").encode()),
        "Shared statement or trailing directive",
    )
    replacement = ""
    if plan.operation == "consolidate":
        require(
            len(node.body) == 3
            and isinstance(node.body[-1], ast.Return)
            and all(
                isinstance(branch, ast.If)
                and not branch.orelse
                and len(branch.body) == 1
                and isinstance(branch.body[0], ast.Return)
                for branch in node.body[:2]
            )
            and ast.dump(node.body[0].body[0]) == ast.dump(node.body[1].body[0])
            and "#" not in node_text(lines, node),
            "Expected two adjacent guards with identical returns",
        )
        first, second, other = node.body
        first.test = ast.BoolOp(ast.Or(), [first.test, second.test])
        node.body = [first, other]
        replacement = ast.unparse(node) + "\n"
    if plan.operation == "simplify":
        # Preserve the guard and move its else block after an unconditional return.
        require(
            len(node.body) == 1 and isinstance(node.body[0], ast.If),
            "Expected one guarded return",
        )
        branch = node.body[0]
        require(
            len(branch.body) == 1
            and isinstance(branch.body[0], ast.Return)
            and len(branch.orelse) == 1
            and isinstance(branch.orelse[0], ast.Return)
            and "#" not in node_text(lines, node),
            "Only two plain returns supported",
        )
        node.body.extend(branch.orelse)
        branch.orelse = []
        replacement = ast.unparse(node) + "\n"
    if plan.operation == "delete":
        require(
            Path(plan.path).stem.startswith("_"), "Only private modules are eligible"
        )
        require(
            len(tree.body) == 1
            and not any(line.lstrip().startswith("#") for line in lines),
            "Only a standalone private helper file can be deleted",
        )
    lines[node.lineno - 1 : node.end_lineno] = [replacement]
    result = "".join(lines)
    if plan.operation not in ("simplify", "consolidate"):
        for path, source in files.items():
            if path == plan.path:
                source = result
            if not source:
                continue
            source = unicodedata.normalize("NFKC", source)
            require(
                not re.search(r"\b" + re.escape(name) + r"\b", source),
                "Reference or export remains",
            )
            if plan.operation == "delete" and path != plan.path:
                require(Path(plan.path).stem not in source, "File still referenced")
            if path.endswith(".py"):
                require(
                    not re.search(
                        r"\b(__dict__|__getattr__|__getattribute__|attrgetter|hasattr|getattr|globals|locals|vars|exec|eval|importlib|__import__|__all__|register|entry_points)\b|import\s+\*",
                        source,
                    ),
                    "Dynamic use requires investigation",
                )
        tree.body.remove(node)
    require(ast.dump(ast.parse(result)) == ast.dump(tree), "Unexpected code change")
    return result


def guide(plan, text):
    require(
        plan.obsolete or plan.duplicate or plan.links,
        "Name exact obsolete paragraphs or links",
    )
    require(
        not re.search(r"(?m)^\s*(?:```|~~~|    \S)", text),
        "Inspect fenced or indented examples manually",
    )
    blocks = text.split("\n\n")
    for paragraph in plan.obsolete + plan.duplicate:
        require(
            not re.search(
                r"(?im)^\s*(?:[#<\[>|~`]|[-=]+$)|migration|historical|decision|backward compatib|security|license",
                paragraph,
            )
            and not paragraph.startswith("#")
            and "```" not in paragraph,
            "Keep sections and example fences",
        )
        matches = [i for i, s in enumerate(blocks) if s.strip() == paragraph]
        duplicate = paragraph in plan.duplicate
        require(len(matches) == (2 if duplicate else 1), "Paragraph evidence changed")
        blocks.pop(matches[-1])
    result = "\n\n".join(blocks)
    for old, new in plan.links.items():
        require(
            all(
                re.fullmatch(r"[a-zA-Z0-9_./#-]+", s)
                and not s.startswith("/")
                and ".." not in Path(s).parts
                for s in (old, new)
            )
            and text.count("](" + old + ")") == 1,
            "Expected one local link",
        )
        result = result.replace("](" + old + ")", "](" + new + ")")
    require(
        all(p.casefold() not in result.casefold() for p in plan.obsolete)
        and all(result.count(p) == 1 for p in plan.duplicate),
        "Obsolete claim or repetition remains",
    )
    return result


def protect_decisions(config, path):
    require(
        all(path not in (b.decision, b.source) for b in config.boundaries),
        "Use a separate reviewed architecture task for mapped components and decisions",
    )


def derive(repo, base, plan):
    path = plan.path
    require(
        re.fullmatch(r"[\w-]+(?:/[\w-]+)*\.(py|md)", path, re.ASCII)
        and not set(Path(path).parts)
        & {
            "vendor",
            "generated",
            "node_modules",
            "migrations",
            "skills",
            "scripts",
            "ci",
            "build",
            "dist",
        },
        "Unsupported or protected path",
    )
    row = workspace.git(repo, "ls-tree", "-z", base, "--", path)
    require(
        row.startswith(b"100644 blob ")
        and row.split(b"\t", 1)[1] == path.encode() + b"\0",
        "Expected a tracked regular file",
    )
    blob = row.split()[2].split(b"\t")[0].decode()
    config, digest = rules.policy(repo, base)
    protect_decisions(config, path)
    require(
        not plan.symbol or plan.operation not in ("guide", "retire"),
        "Incompatible symbol",
    )
    require(
        plan.operation == "guide"
        or not (plan.obsolete or plan.duplicate or plan.links),
        "Guide edits need a separate task",
    )
    files, gaps, excluded = rules.snapshot(repo, base, config)
    text = files.get(path)
    require(
        text
        and not gaps
        and len(text.encode()) <= 128000
        and "\r" not in text
        and "\0" not in text,
        "Unsupported source or incomplete snapshot",
    )
    require(
        sum(k.casefold() == path.casefold() for k in files) == 1,
        "Ambiguous file identity",
    )
    ids = []
    declared = []
    if plan.operation == "retire":
        require(
            not excluded
            and not any(
                Path(name).name == "conftest.py"
                or (
                    source
                    and name.endswith(".py")
                    and re.search(
                        r"pytest_(generate_tests|collection|collect|plugins)|__test__|globals\(",
                        source,
                    )
                )
                for name, source in files.items()
            ),
            "Dynamic collection requires separate investigation",
        )
        declared = [
            path + "::" + n.name
            for n in ast.parse(text).body
            if isinstance(n, ast.FunctionDef)
        ]
        require(
            re.fullmatch(r"(tests/)?test_\w+\.py", path), "Expected a pytest module"
        )
        result, ids = retire(plan, text)
    else:
        workspace.protect(repo, [path])
        require(not plan.removals, "Retirement requires a dedicated task")
        if plan.operation == "guide":
            require(
                path.endswith(".md")
                and Path(path).name.lower()
                not in ("agents.md", "claude.md", "copilot-instructions.md")
                and not re.search(
                    "migration|decision|history|changelog|release|security|license",
                    path,
                    re.I,
                ),
                "Protect historical decisions and migration guides",
            )
            result = guide(plan, text)
        else:
            require(
                path.endswith(".py")
                and not excluded
                and Path(path).name not in ("__init__.py", "setup.py", "__main__.py"),
                "Incomplete caller scope or protected module",
            )
            for name, source in files.items():
                if source is None and name not in (rules.CONFIG, ".gitignore"):
                    require(
                        name.endswith((".toml", ".txt", ".ini", ".cfg", ".json")),
                        "Unsupported caller format",
                    )
                    require(
                        int(workspace.git(repo, "cat-file", "-s", base + ":" + name))
                        <= 64000,
                        "Caller input too large",
                    )
                    files[name] = workspace.git(
                        repo, "cat-file", "blob", base + ":" + name
                    ).decode()
            result = code(plan, text, files)
    require(
        text != result and (plan.operation == "delete" or result.strip()),
        "Empty replacement is not deletion",
    )
    return result, dict(
        blob=blob,
        policy=digest,
        removed=ids,
        declared=declared,
        after=None if plan.operation == "delete" else sha(result.encode()),
    )


def apply(root, plan, result):
    if plan.operation == "delete":
        workspace.git(root, "rm", "--", plan.path)
    else:
        from ..models import Proposal, Task

        task = Task(
            id="cleanup",
            title="Cleanup",
            description=plan.reason,
            allowed_paths=[plan.path],
            acceptance_criteria=[plan.preserve],
        )
        workspace.apply(
            root,
            task,
            Proposal(
                summary="Exact cleanup", files=[dict(path=plan.path, content=result)]
            ),
        )
    return workspace.git(root, "diff", "--cached", "--binary", "--no-renames", "HEAD")
