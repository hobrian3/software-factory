"""Paired review evaluations use a separate private factory queue per experiment."""

import json
import re
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from uuid import uuid4

from .. import verification, workspace
from ..agents.reviewer import DEFAULT_REVIEWER
from ..artifacts import Run, connect, write
from ..execution.review import evaluate
from ..execution.worker import execute
from ..metrics import measurements
from ..models import Check, Verification
from ..replay import read_checked, reconstruct, recorded_manifest
from ..test_quality import flags
from ..verification.engine import image_id
from .corpus import BASE, CASES

PROFILE = b"""image = "python:3.12-slim"
command = ["python", "-B", "processor.py"]
tests = "acceptance.py"
timeout_seconds = 15
"""


def delivery(
    directory, db, repo, case, *, proposals=(), agent="scripted", retries=0, **settings
):
    run = Run(directory, db)
    data, expected = case.visible
    description = (
        "Read one JSON input from stdin and write one JSON result. Example input: "
        + json.dumps(data)
    )
    task = f"""id = "processor"
title = "Implement the JSON processor"
description = {json.dumps(description)}
allowed_paths = ["processor.py"]
acceptance_criteria = [{json.dumps(case.requirement)}]
"""
    public = (
        f"def test_result(execute):\n    assert execute({data!r}) == {expected!r}\n"
    )
    for number, source in enumerate(proposals, 1):
        write(
            run.path / f"{number}.json",
            dict(
                summary="Update processor",
                files=[dict(path="processor.py", content=source)],
            ),
        )
    if agent == "scripted" and settings.get("review_mode", "off") != "off":
        folder = run.path / "responses"
        folder.mkdir()
        write(
            folder / "1.json",
            dict(
                schema_version=1,
                verdict="passed",
                summary="Scripted control",
                findings=[],
            ),
        )
        settings.update(review_fixtures=str(folder), review_agent="scripted")
    run.enqueue(
        task.encode(),
        (directory / "verification.toml").read_bytes(),
        public.encode(),
        repo=str(repo),
        task_id="processor",
        fixtures=str(run.path),
        agent=agent,
        execution_type="scripted" if agent == "scripted" else "live",
        base_commit=workspace.git(repo, "rev-parse", "HEAD").decode().strip(),
        max_retries=retries,
        agent_timeout_seconds=90,
        run_timeout_seconds=450,
        **settings,
    )
    execute(run)
    return run


def candidate(directory, db, repo, case, defective):
    run = delivery(directory, db, repo, case, proposals=[case.render(defective)])
    r = run.report
    if r["status"] != "passed":
        raise ValueError(
            f"Visible check failed for {run.path.name}, inspect report.json"
        )
    return run


def holdout(run, case, defective=None, tests=None):
    r = run.report
    manifest = recorded_manifest(run)
    data, expected, broken = case.hidden
    suite = run.path / "holdout.py"
    calibration = ""
    if defective is not None:
        calibration = f"""
    if canonical(result) != canonical({(broken if defective else expected)!r}):
        pytest.exit("Unexpected fixture behavior", returncode=4)"""
    suite.write_text(f"""import json
import pytest

def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)

def test_contract(execute):
    try:
        result = execute({data!r})
    except Exception:
        if {defective is not None}:
            pytest.exit("Fixture failed to produce JSON", returncode=4)
        raise
{calibration}
    assert canonical(result) == canonical({expected!r})
""")
    spec = Verification.load(run.path / "verification.toml")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "change.patch").write_bytes(
            read_checked(run.path / "change.patch", r["patch_sha256"])
        )
        root = reconstruct(folder, manifest)
        result = verification.verify(
            root, spec, suite, r["image_id"], spec.timeout_seconds
        )
        if tests is not None:
            (root / "test_generated.py").write_bytes(tests)
            workspace.prepare_source(root)
            check = Check(
                name="generated",
                command=[
                    "python",
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "--tb=short",
                    "test_generated.py",
                ],
                timeout_seconds=15,
            )
            probe = verification.project_check(
                root, image_id("software-factory-python:local"), check
            )
            write(run.path / "probe.json", probe)
    write(run.path / "holdout.json", result)
    if defective is not None and result["checks"] != {
        ("failed" if defective else "passed"): 1
    }:
        raise ValueError("Hidden check did not establish the expected behavior")
    return result["status"]


def score(case, defective, review):
    if review["status"] != "completed":
        return dict(outcome="error", match=None)
    findings = review["findings"]
    for index, f in enumerate(findings):
        text = f["description"] + " " + f["evidence"]
        if (
            defective
            and f["file"] == "processor.py"
            and f["line"] == case.line
            and f["category"] == case.category
            and re.search(case.mechanism, text, re.I)
            and re.search(case.consequence, text, re.I)
        ):
            return dict(
                outcome="tp",
                match=index,
                severity_correct=f["severity"] == case.severity,
            )
    if defective:
        outcome = "fn"
    elif findings:
        outcome = "fp"
    elif review["verdict"] == "passed":
        outcome = "tn"
    else:
        outcome = "abstained"
    return dict(outcome=outcome, match=None)


def ratio(n, d):
    return n / d if d else None


def summarize(rows):
    counts = Counter(row["outcome"] for row in rows)
    tp, fp, tn, fn = (counts[k] for k in ("tp", "fp", "tn", "fn"))
    reviews = [row["review"] for row in rows]
    total = sum(len(r["findings"]) for r in reviews)
    groups = defaultdict(set)
    for row in rows:
        r = row["review"]
        signature = tuple(
            sorted(
                (f["file"], f["line"], f["category"], f["severity"])
                for f in r["findings"]
            )
        )
        groups[r["patch_sha256"]].add((row["outcome"], r["verdict"], signature))
    repeated = Counter(r["patch_sha256"] for r in reviews)
    eligible = [
        groups[key]
        for key, n in repeated.items()
        if n > 1 and all(s[0] != "error" for s in groups[key])
    ]
    return dict(
        reviews=len(rows),
        execution_failures=counts["error"],
        abstentions=counts["abstained"],
        candidate=dict(
            tp=tp,
            fp=fp,
            tn=tn,
            fn=fn,
            precision=ratio(tp, tp + fp),
            recall=ratio(tp, tp + fn),
            false_positive_rate=ratio(fp, fp + tn),
        ),
        finding=dict(
            tp=tp,
            fp=total - tp,
            fn=fn,
            precision=ratio(tp, total),
            recall=ratio(tp, tp + fn),
            severity_accuracy=ratio(
                sum(row.get("severity_correct", False) for row in rows), tp
            ),
        ),
        mean_seconds=ratio(sum(r["duration_seconds"] for r in reviews), len(rows)),
        repeated_candidates=len(eligible),
        consistency=ratio(sum(len(g) == 1 for g in eligible), len(eligible)),
        **measurements(reviews),
    )


def select(suite):
    cases = CASES if suite == "regression" else [c for c in CASES if c.name == suite]
    if not cases:
        raise ValueError(
            "Unknown suite. Choose regression or " + ", ".join(c.name for c in CASES)
        )
    return cases


def setup(out):
    directory = out / "evaluations" / uuid4().hex
    directory.mkdir(mode=0o700, parents=True)
    image = image_id("python:3.12-slim")
    (directory / "verification.toml").write_bytes(
        PROFILE.replace(b"python:3.12-slim", image.encode())
    )
    repo = directory / "repo"
    repo.mkdir()
    (repo / "processor.py").write_text(BASE)
    workspace.git(repo, "init")
    workspace.git(repo, "add", "processor.py")
    workspace.git(
        repo,
        "-c",
        "user.name=Factory",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-m",
        "Initial processor",
        commit_date="2000-01-01T00:00:00Z",
    )
    return directory, repo


def pairs(directory, db, repo, cases, tests=None):
    for case in cases:
        for defective in (True, False):
            run = candidate(directory, db, repo, case, defective)
            yield run, case, defective, holdout(run, case, defective, tests)


def validate(out, suite, tests):
    cases = select(suite)
    if tests and len(cases) != 1:
        raise ValueError("Select one scenario with --suite for --tests")
    if tests and tests.stat().st_size > 128_000:
        raise ValueError("Test file exceeds 128 KB")
    source = tests.read_bytes() if tests else None
    directory, repo = setup(out)
    rows = []
    warnings = flags(source) if tests else []
    if tests:
        (directory / "generated.py").write_bytes(source)
    with closing(connect(directory)) as db:
        for run, case, defective, status in pairs(directory, db, repo, cases, source):
            row = dict(
                scenario=case.name,
                defective=defective,
                run_id=run.path.name,
                patch_sha256=run.report["patch_sha256"],
                public="passed",
                hidden=status,
            )
            if tests:
                probe = json.loads((run.path / "probe.json").read_text())
                row["generated_tests"] = probe["status"]
                if (
                    probe["exit_code"] == 1
                    and "AssertionError" not in probe["output"]
                    and "E       assert " not in probe["output"]
                ):
                    warnings.append("check_unexpected_test_failure")
                if probe["status"] == "passed" and defective:
                    warnings.append("surviving_defect")
                elif probe["exit_code"] == 1 and not defective:
                    warnings.append("fails_reference_check_specification")
                elif probe["exit_code"] not in (0, 1):
                    warnings.append("test_execution_error")
            rows.append(row)
    report = dict(
        version=1,
        directory=str(directory),
        execution_type="scripted",
        validated_pairs=len(cases),
        rows=rows,
        test_quality_flags=sorted(set(warnings)),
    )
    write(directory / "validation.json", report)
    return report


def experiment(out, suite, repeat, live, model, max_calls, provider=DEFAULT_REVIEWER):
    cases = select(suite)
    calls = len(cases) * 2 * repeat
    if live and (not max_calls or calls > max_calls):
        raise ValueError(
            f"Live evaluation requires {calls} calls. Supply an explicit --max-calls budget"
        )
    if not live and (model or max_calls):
        raise ValueError("Model and call budget require --live")
    directory, repo = setup(out)
    rows = []
    report = dict(
        version=1,
        suite=suite,
        repeat=repeat,
        execution_type="live" if live else "scripted",
        directory=str(directory),
        model=model,
        provider=provider if live else "scripted",
        rows=rows,
    )
    with closing(connect(directory)) as db:
        batch = list(pairs(directory, db, repo, cases))
        for i in range(1, repeat + 1):
            Random(i).shuffle(batch)
            if not live:
                write(
                    directory / f"{i}.json",
                    dict(
                        schema_version=1,
                        verdict="passed",
                        summary="Scripted negative control",
                        findings=[],
                    ),
                )
            for run, case, defective, status in batch:
                review = evaluate(
                    run,
                    mode="advisory",
                    fixtures=None if live else directory,
                    model=model,
                    standalone=True,
                    provider=provider,
                )
                rows.append(
                    dict(
                        scenario=case.name,
                        expected_category=case.category if defective else None,
                        expected_severity=case.severity if defective else None,
                        expected_line=case.line if defective else None,
                        iteration=i,
                        defective=defective,
                        hidden=status,
                        review=review,
                        **score(case, defective, review),
                    )
                )
                write(directory / "evaluation.json", report)
    report["metrics"] = summarize(rows)
    write(directory / "evaluation.json", report)
    return report
