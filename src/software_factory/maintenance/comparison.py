"""Local, operator-authorized experiment. No dispatch or publication capability."""

import fcntl
import json
import math
import re
import statistics
import time
import tomllib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import typer
from pydantic import Field

from .. import harness, observations, workspace
from ..artifacts import connect, now, write
from ..harness.config import parse, resolve
from ..models import Model, Text
from . import ERRORS, app, cleanup, delivery, schema
from .operations import require, sha

ROUTES = ("base", "refactor", "replacement")


class Experiment(Model):
    path: Text
    requirement: Text
    cases: list[Text] = Field(min_length=2, max_length=32)
    samples: int = Field(ge=3, le=10)
    minimum_percent: int = Field(ge=1, le=90)
    objective: Literal["verification_seconds"]
    component: Literal["pure-stateless"]
    review: Literal["independent"]


class Assessment(Model):
    evidence: Text
    reviewer: Text
    verdict: Literal["passed", "changes_requested", "unverified"]
    diff_and_design: Text
    limitations: Text


def choose(samples, minimum, count):
    for name in ROUTES:
        values = samples.get(name, [])
        if len(values) != count or not all(math.isfinite(v) and v > 0 for v in values):
            return "inconclusive"
        if max(values) - min(values) > statistics.median(values) * 0.25:
            return "inconclusive"

    def faster(a, b):
        return max(samples[a]) <= min(samples[b]) * (1 - minimum / 100)

    if faster("replacement", "base") and faster("replacement", "refactor"):
        return "replacement"
    if faster("refactor", "base"):
        return "refactor"
    return "keep"


def checkout(repo, root, base, path, patch=None):
    workspace.snapshot(repo, root, base)
    workspace.protect(root, [path])
    require(
        workspace.git(root, "ls-tree", base, "--", path).startswith(b"100644 blob "),
        "Select one tracked regular module",
    )
    if patch:
        workspace.git(root, "apply", "--index", "--", str(patch))
        require(
            workspace.git(root, "diff", "--cached", "--name-only", "-z")
            == path.encode() + b"\0"
            and workspace.git(root, "ls-files", "--stage", "--", path).startswith(
                b"100644 "
            )
            and workspace.safe_file(root, path).stat().st_size in range(1, 256001),
            "Only replace the approved module",
        )
    return workspace.git(root, "write-tree").decode().strip()


def freeze(repo, path):
    raw = cleanup.private(repo, path)
    plan = Experiment.model_validate(tomllib.loads(raw))
    require(
        re.fullmatch(r"(?:[a-zA-Z_]\w*/)*[a-zA-Z_]\w*\.py", plan.path)
        and not set(Path(plan.path).parts)
        & {
            "tests",
            "test",
            "scripts",
            "setup.py",
            "__init__.py",
            "__main__.py",
            "noxfile.py",
        },
        "Select a pure application module",
    )
    folder = path.parent
    profile, files, checks = cleanup.profile(repo, folder / "verification.toml")
    spec = parse(profile)
    require(
        spec.capabilities == ["commands", "data"]
        and not spec.application
        and spec.data.command == ["python", "-B", plan.path]
        and all(job.cwd == "." for job in spec.runtimes().values()),
        "Use pytest then an independent JSON module check",
    )
    cases = json.loads(files["cases.json"])
    require(
        len(set(plan.cases)) == len(cases) == len(plan.cases)
        and len({cleanup.digest(c["input"]) for c in cases}) == len(cases),
        "Map each distinct input to a unique case",
    )
    for key, case in zip(plan.cases, cases, strict=True):
        case["check_id"] = key
    files["cases.json"] = json.dumps(cases, allow_nan=False).encode()
    checks["named_cases"] = sha(files["cases.json"])
    owner = observations.repository_id(repo)
    base = workspace.revision(repo)
    require(owner, "Missing repository identity")
    trees = {
        "base": workspace.git(repo, "rev-parse", base + "^{tree}").decode().strip()
    }
    patches = {}
    for name in ROUTES[1:]:
        patches[name] = cleanup.private(repo, folder / (name + ".patch")).encode()
        with TemporaryDirectory() as tmp:
            patch = Path(tmp) / "change.patch"
            patch.write_bytes(patches[name])
            trees[name] = checkout(repo, Path(tmp) / "source", base, plan.path, patch)
    require(len(set(trees.values())) == 3, "Provide distinct alternatives")
    design = cleanup.private(repo, folder / "decision.md")
    from .architecture import SECTIONS

    require(
        all(
            section
            in {
                part.partition("\n")[0]
                for part in re.split(r"^## ", design, flags=re.M)[1:]
                if part.partition("\n")[2].strip()
            }
            for section in SECTIONS
        ),
        "Complete both alternatives in the architecture decision",
    )
    frozen = dict(
        version=1,
        harness=harness.fingerprint(),
        evaluator=sha(Path(__file__).read_bytes()),
        repository=owner,
        base=base,
        trees=trees,
        plan=plan.model_dump(),
        policy=sha(raw.encode()),
        design=sha(design.encode()),
        checks=checks,
        patches={k: sha(v) for k, v in patches.items()},
        budget={
            k: [v.cpus, v.memory_mb, v.timeout_seconds]
            for k, v in spec.runtimes().items()
        },
    )
    return frozen, {
        **files,
        "verification.toml": profile,
        "decision.md": design.encode(),
        **{k + ".patch": v for k, v in patches.items()},
    }


def evaluate(repo, folder, frozen, record, save, replay=False):
    plan = Experiment.model_validate(frozen["plan"])
    require(
        frozen["harness"] == harness.fingerprint()
        and frozen["evaluator"] == sha(Path(__file__).read_bytes()),
        "Verification implementation changed",
    )
    checks = frozen["checks"]
    raw = (folder / "verification.toml").read_bytes()
    require(sha(raw) == checks["profile"], "Verification profile changed")
    spec = parse(raw)
    resolve(spec, dict(checks["images"]))
    baseline = None
    samples = {key: [] for key in ROUTES}
    steps = record["steps"]

    def verify(root, name, phase):
        nonlocal baseline
        require(
            sha((folder / "cases.json").read_bytes()) == checks["named_cases"],
            "Expected outputs changed",
        )
        workspace.prepare_source(root)
        tree = workspace.git(root, "write-tree").decode().strip()
        require(tree == frozen["trees"][name], "Candidate identity changed")
        start = time.monotonic()
        result = harness.verify_candidate(
            root,
            spec,
            folder / "acceptance.py",
            folder / str(len(steps)),
            spec.image,
            replay=replay,
        )
        elapsed = time.monotonic() - start
        outcomes = next(
            (
                c.get("checks", {}).get("cases", {})
                for c in result["project_checks"]
                if c["name"] == "data"
            ),
            {},
        )
        steps.append(
            dict(
                phase=phase,
                route=name,
                tree=tree,
                seconds=elapsed,
                status=result["status"],
                pytest=result.get("pytest", {}).get("cases", {}),
                acceptance={key: outcomes.get(key, "missing") for key in plan.cases},
            )
        )
        save()
        if baseline is None:
            delivery.passing(result)
            baseline = result
        else:
            delivery.projected(baseline, result, {"removed": []})
        require(
            outcomes == dict.fromkeys(plan.cases, "passed"),
            "Incomplete independent cases",
        )
        return elapsed

    def trial(name, phase, rollback=False):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            patch = folder / (name + ".patch") if name != "base" else None
            checkout(repo, root, frozen["base"], plan.path, patch)
            seconds = verify(root, name, phase)
            if rollback:
                workspace.git(root, "update-index", "--refresh")
                workspace.git(root, "apply", "--index", "--reverse", "--", str(patch))
                require(
                    not workspace.git(root, "status", "--porcelain"),
                    "Rollback did not restore the clean base",
                )
                verify(root, "base", "rollback")
                record["rollback"] = "passed"
            return seconds

    if replay:
        for name in ROUTES:
            trial(name, "replay")
        return
    for name in ROUTES:
        trial(name, "qualification")
    for i in range(plan.samples):
        for name in ROUTES[i % 3 :] + ROUTES[: i % 3]:
            samples[name].append(trial(name, "sample"))
    choice = choose(samples, plan.minimum_percent, plan.samples)
    record["measurements"] = {
        k: dict(raw=v, median=statistics.median(v), spread=max(v) - min(v))
        for k, v in samples.items()
    }
    if choice in ROUTES[1:]:
        trial(choice, "confirmation", True)
    record.update(
        provisional=choice, status="awaiting_review" if choice in ROUTES[1:] else choice
    )


def experiment(repo, plan, action, approve, key, review):
    out = observations.home().resolve()
    from ..issue_delivery import external

    external(repo, out)
    owner = observations.repository_id(repo)
    if action == "preview":
        frozen, _ = freeze(repo, plan)
        return dict(approval=cleanup.digest(frozen), frozen=frozen)
    require(re.fullmatch("[0-9a-f]{64}", key), "Supply the preview ID")
    folder = out / ("comparison-" + key)
    path = folder / "record.json"
    with closing(connect(out)) as db, (out / "worker.lock").open("a") as lock:
        schema(db)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == "run":
            frozen, files = freeze(repo, plan)
            require(
                approve == key == cleanup.digest(frozen),
                "Stale approval. Preview again",
            )
            require(
                not folder.exists(),
                "Inspect existing experiment. Never overwrite uncertain work",
            )
            folder.mkdir(mode=0o700)
            for file, data in files.items():
                (folder / file).write_bytes(data)
            record = dict(
                frozen=frozen,
                inputs={k: sha(v) for k, v in files.items()},
                started=now(),
                steps=[],
                status="interrupted",
            )

            def save():
                write(path, record)

            save()
            try:
                evaluate(repo, folder, frozen, record, save)
                require(freeze(repo, plan)[0] == frozen, "Approval inputs changed")
            except ERRORS as exc:
                record.update(
                    status="unverified",
                    provisional=None,
                    reason=str(exc)[:240]
                    if type(exc) is ValueError
                    else type(exc).__name__,
                )
            save()
            with db:
                db.execute(
                    "INSERT INTO maintenance_reports VALUES(?,?,?,?)",
                    (
                        owner,
                        key,
                        "comparison",
                        json.dumps(
                            dict(
                                repository=owner,
                                status=record["status"],
                                reason=["comparison"],
                                findings=[],
                                digest=cleanup.digest(record),
                            )
                        ),
                    ),
                )
        if folder.is_dir() and not path.exists():
            return dict(status="interrupted", id=key)
        record = json.loads(path.read_bytes())
        frozen = record["frozen"]
        require(
            owner == frozen["repository"] and cleanup.digest(frozen) == key,
            "Wrong checkout or experiment",
        )
        row = db.execute(
            "SELECT result FROM maintenance_reports WHERE owner=? AND id=? AND kind='comparison'",
            (owner, key),
        ).fetchone()
        if not row:
            return dict(status="interrupted", id=key)
        evidence = cleanup.digest(record)
        require(
            json.loads(row[0])["digest"] == evidence
            and all(
                sha((folder / k).read_bytes()) == v for k, v in record["inputs"].items()
            ),
            "Evidence changed",
        )
        response = dict(id=key, evidence=evidence, **record)
        stored = json.loads(row[0])

        def persist():
            with db:
                db.execute(
                    "UPDATE maintenance_reports SET result=? WHERE owner=? AND id=? AND kind='comparison'",
                    (json.dumps(stored), owner, key),
                )

        receipt = stored.get("review")
        if action == "review":
            require(
                record["status"] == "awaiting_review"
                and receipt is None
                and stored.get("replay") == "matched"
                and approve == key
                and freeze(repo, plan)[0] == frozen,
                "Review requires successful replay and unchanged eligible evidence",
            )
            result = Assessment.model_validate_json(cleanup.private(repo, review))
            require(
                result.evidence == evidence, "Review does not identify this experiment"
            )
            stored["review"] = receipt = result.model_dump()
            persist()
        if receipt:
            response["review"] = Assessment.model_validate(receipt).model_dump()
            require(receipt["evidence"] == evidence, "Review mismatch")
            response["status"] = "reviewed"
        if action == "replay":
            require(
                record["status"] in {"awaiting_review", "keep", "inconclusive"},
                "Only completed evaluations can replay",
            )
            require(
                stored.get("replay") in (None, "matched"),
                "Reconcile previous interrupted or failed replay",
            )
            stored["replay"] = "interrupted"
            persist()
            repeated = {"steps": []}
            try:
                with TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    for file in record["inputs"]:
                        (root / file).write_bytes((folder / file).read_bytes())
                    evaluate(repo, root, frozen, repeated, lambda: None, True)
                    fields = ("route", "tree", "pytest", "acceptance", "status")
                    response["matches"] = all(
                        all(a[k] == b[k] for k in fields)
                        for a, b in zip(
                            record["steps"][:3], repeated["steps"], strict=True
                        )
                    )
            except ERRORS:
                response["matches"] = False
            stored["replay"] = "matched" if response["matches"] else "mismatch"
            stored["replayed_steps"] = repeated["steps"]
            persist()
        response["replay"] = stored.get("replay")
        if response["replay"] in ("interrupted", "mismatch"):
            response["status"] = "unverified"
        if action == "review" and result.verdict == "passed":
            response.update(
                recommendation=record["provisional"],
                patch=str(folder / (record["provisional"] + ".patch")),
            )
        return response


@app.command()
def compare(
    action: Literal["preview", "run", "inspect", "review", "replay"],
    repo: Path = Path("."),
    plan: Path | None = None,
    id: str = "",
    approve: str = "",
    review: Path | None = None,
):
    """Compare a local pure module. Preview freezes inputs. Run requires --approve ID. No publication."""
    if (action in ("preview", "run", "review") and not plan) or (
        action == "review" and not review
    ):
        raise typer.BadParameter(
            "Provide --plan for preview/run/review and --review for review"
        )
    try:
        result = experiment(repo.resolve(), plan, action, approve, id, review)
    except ERRORS as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(result, sort_keys=True))
    if (
        result.get("status") in {"unverified", "interrupted"}
        or result.get("matches") is False
    ):
        raise typer.Exit(2)
