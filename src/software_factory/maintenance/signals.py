"""Narrow static signals for investigation. No inferred permission to delete."""

import ast
import hashlib
import re

from ..models import Model, Text


class Release(Model):
    guide: Text
    heading: Text
    version: Text | None = None
    archives: list[Text] = []


def installation(files, release, gaps, finding):
    if not release.version or not release.archives:
        gaps.add("missing_release_metadata")
        return
    guide = files.get(release.guide) or ""
    lines = guide.splitlines()
    if lines.count(release.heading) != 1:
        gaps.add("missing_install_section")
        return
    start = lines.index(release.heading)
    section = []
    for line in lines[start + 1 :]:
        if line.startswith("#"):
            break
        section.append(line)
    text = "\n".join(section)
    observed = set(re.findall(r"[\w.-]+\.tar\.gz", text))
    allowed = set(release.archives)
    expanded = {s.replace("VERSION", release.version): s for s in allowed}
    if {expanded.get(x, x) for x in observed} != allowed or stale(text, release):
        finding(
            "DOC_INSTALL",
            release.guide,
            start + 1,
            release.heading,
            after=dict(
                archives=sorted(observed)[:16],
                versions=sorted(
                    set(
                        re.findall(r"/releases/(?:tag|download)/v(\d+\.\d+\.\d+)", text)
                    )
                )[:16],
            ),
        )


def stale(text, release):
    return any(
        v != release.version
        for v in re.findall(
            r"(?:/releases/(?:tag|download)/v|-)(\d+\.\d+\.\d+)(?=-offline-|[/\s)`'\"]|$)",
            text,
        )
    )


def investigate(tree, path, seen, release, finding):
    producers = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and any(
            ast.unparse(d) == "pytest.fixture" for d in node.decorator_list
        ):
            last = node.body[-1]
            if isinstance(last, ast.Return) and isinstance(last.value, ast.Call):
                producers[node.name] = ast.dump(last.value.func)
    for fn in tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        test = fn.name.startswith("test_")
        private = fn.name.startswith("_") and not fn.name.startswith("__")
        fixture = any(
            ast.unparse(d) in ("pytest.fixture", "fixture") for d in fn.decorator_list
        )
        nodes = list(ast.walk(fn)) if test or private else []

        def flag(rule, node, suffix="", fn=fn, **extra):
            fingerprint = hashlib.sha256(ast.dump(fn).encode()).hexdigest()
            finding(
                rule, path, node.lineno, fn.name + suffix, after=fingerprint, **extra
            )

        if (
            test
            and release
            and release.version
            and any(
                isinstance(n, ast.Constant)
                and isinstance(n.value, str)
                and ("/releases/" in n.value or "-offline-" in n.value)
                for n in nodes
            )
        ):
            for n in nodes:
                if isinstance(n, ast.Assert) and stale(ast.unparse(n.test), release):
                    flag("INSTALL_PIN", n)
        if fixture or (private and not fn.decorator_list):
            shape = (
                type(fn),
                fixture,
                ast.dump(fn.args),
                ast.dump(ast.Module(fn.body, [])),
            )
            if shape in seen:
                flag("HELPER_COPY", fn, retained=seen[shape])
            seen.setdefault(shape, f"{path}:{fn.lineno} {fn.name}")
        if (
            not test
            and not fixture
            and not fn.decorator_list
            and path.split("/")[-1].startswith("test_")
        ):
            body = fn.body[:-1] if isinstance(fn.body[-1], ast.Return) else fn.body
            if len(body) >= 2:
                prefix = (fn.name, ast.dump(fn.args), ast.dump(ast.Module(body, [])))
                if prefix in seen:
                    flag("SHARED_SETUP", fn, retained=seen[prefix])
                seen.setdefault(prefix, f"{path}:{fn.lineno} {fn.name}")
        if (fn.decorator_list and not test) or not (test or private):
            continue
        loaded = {
            n.id
            for n in nodes
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
        }
        if loaded.intersection({"locals", "vars", "eval", "exec"}):
            continue
        for arg in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs:
            if arg.arg not in loaded and not arg.arg.startswith("_"):
                rule = "SETUP_UNUSED" if test else "PRIVATE_ARGUMENT"
                if (
                    test
                    and arg.arg in producers
                    and any(
                        isinstance(n, ast.Call)
                        and ast.dump(n.func) == producers[arg.arg]
                        for n in nodes
                    )
                ):
                    rule = "REPEATED_SETUP"
                flag(rule, arg, "." + arg.arg)
        if not test:
            continue
        calls = set()
        for n in nodes:
            if isinstance(n, (ast.Expr, ast.Assert)):
                call = n.value if isinstance(n, ast.Expr) else n.test
                if isinstance(call, ast.Call) and any(
                    k.arg == "code"
                    and isinstance(k.value, ast.Constant)
                    and k.value.value == 2
                    for k in call.keywords
                ):
                    flag("EXIT_ONLY", n)
            if (
                isinstance(n, ast.Assign)
                and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
                and isinstance(n.value, ast.Call)
            ):
                shape = ast.dump(n.value)
                name = n.targets[0].id
                if shape in calls and name not in loaded and not name.startswith("_"):
                    flag("REPEATED_SETUP", n, "." + name)
                calls.add(shape)
