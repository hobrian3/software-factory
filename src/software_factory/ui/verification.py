"""Compare only explicit check identities within one recorded input set."""

import json
import os
import re
from collections import Counter
from itertools import islice
from xml.etree import ElementTree

from ..harness.requirements import outcomes
from .summary import artifact, digest, label, number, read_file, state


class _Inconsistent(ValueError):
    """Only fixed, safe diagnostics may reach the viewer."""


def _outcome(case):
    markers = {
        status
        for tag, status in (
            ("error", "error"),
            ("failure", "failed"),
            ("skipped", "skipped"),
        )
        if case.find(tag) is not None
    }
    status, result = case.get("status", "run"), case.get("result", "completed")
    declared = {
        "passed": "passed",
        "failed": "failed",
        "failure": "failed",
        "skipped": "skipped",
        "error": "error",
        "notrun": "unexecuted",
        "suppressed": "unexecuted",
    }
    markers.update(declared[v] for v in (status, result) if v in declared)
    if len(markers) > 1:
        raise _Inconsistent("Inconsistent report · contradictory case outcomes")
    if markers and "passed" not in markers:
        return markers.pop()
    if status not in ("run", "passed") or result not in ("completed", "passed"):
        return "unknown"
    return "passed"


def _suite(suite, tests, depth=0):
    # Count the entire subtree, including cases beyond the display limit.
    if depth > 32:
        raise ValueError
    counts = Counter()
    for case in suite:
        if case.tag in ("testsuite", "testsuites"):
            counts.update(_suite(case, tests, depth + 1))
        elif case.tag == "testcase":
            if not case.get("name"):
                raise ValueError
            outcome = _outcome(case)
            counts["tests"] += 1
            counts[
                {"failed": "failures", "error": "errors", "unexecuted": "disabled"}.get(
                    outcome, outcome
                )
            ] += 1
            if len(tests) < 200:
                tests.append(
                    dict(
                        name=label(case.get("name"), "Hidden test identity"),
                        suite=label(case.get("classname"), None),
                        status=outcome,
                        seconds=number(float(case.get("time", "-1"))),
                        retry=label(case.get("retry"), None),
                    )
                )
    for field in ("tests", "failures", "errors", "skipped", "disabled", "passed"):
        value = suite.get(field)
        if value is not None and (
            not re.fullmatch("[0-9]+", value) or int(value) != counts[field]
        ):
            if field == "tests":
                raise _Inconsistent("Incomplete report · case count mismatch")
            raise _Inconsistent("Inconsistent report · outcome count mismatch")
    return counts


def junit(root, n, i, a, ref):
    # No path supplied by the project or XML is followed.
    if not ref:
        return [], "Aggregate only · no individual report recorded"
    if (
        not isinstance(ref, dict)
        or not digest(a.get("patch_sha256"))
        or (
            ref.get("run_id"),
            ref.get("attempt"),
            ref.get("patch_sha256"),
            ref.get("index"),
        )
        != (root.name, n, a["patch_sha256"], i)
    ):
        return [], "Report belongs to a different execution or candidate"
    if ref.get("truncated"):
        return [], "Truncated report"
    try:
        raw = artifact(
            root, f"attempts/{n:03d}/evidence/check-{i}.xml", ref.get("sha256"), 131072
        )
        if b"<!" in raw or b"\0" in raw:
            raise ValueError
        xml = ElementTree.fromstring(raw.decode("utf-8"))
        if xml.tag not in ("testsuite", "testsuites"):
            raise ValueError
        for node in xml.iter():
            if any(
                node.get(flag, "").strip().lower() in ("true", "1")
                for flag in ("truncated", "incomplete")
            ):
                return [], "Incomplete report · truncated evidence"
            for child in node:
                tag = child.tag.rsplit("}", 1)[-1]
                if tag in ("testcase", "testsuite", "testsuites"):
                    if child.tag != tag or node.tag not in ("testsuite", "testsuites"):
                        return [], "Inconsistent report · unexpected case structure"
                elif tag in ("failure", "error", "skipped"):
                    if child.tag != tag or node.tag != "testcase":
                        return [], "Inconsistent report · unexpected outcome structure"
        tests = []
        counts = _suite(xml, tests)
        if counts["tests"] > len(tests):
            return tests, "Showing first 200 cases"
        return (
            tests,
            "JUnit · project-reported detail only"
            if tests
            else "Report contains no test cases",
        )
    except _Inconsistent as exc:
        return [], str(exc)
    except OSError:
        return [], "Recorded report missing"
    except (ValueError, ElementTree.ParseError, LookupError) as exc:
        return [], "Report digest mismatch" if str(
            exc
        ) == "Digest mismatch" else "Malformed or oversized report"


def comparison(old, new):
    return {
        ("failed", "failed"): "Existing failure",
        ("passed", "failed"): "New failure",
        ("failed", "passed"): "Corrected",
        ("passed", "passed"): "Still passing",
    }.get((old, new), "Not comparable")


def requirements(root, r):
    mapping = {
        x["id"]: x["check_id"]
        for x in r.get("requirements", {}).get("requirements", [])[:32]
        if re.fullmatch("R[1-9][0-9]{0,8}", x["id"])
    }
    headings = {}
    expected = r.get("extra_inputs", {}).get("spec.md")
    if expected:
        try:
            text = artifact(root, "spec.md", expected).decode()
            for key, title in re.findall(r"^## (R[1-9][0-9]{0,8}) — (.+)$", text, re.M)[
                :64
            ]:
                headings[key] = label(title, "Summary withheld")
        except (ValueError, OSError):
            pass
    return [
        (k, headings.get(k), mapping.get(k))
        for k in dict.fromkeys([*headings, *mapping])
    ]


def replays(root, r, n):
    result = []
    directory = root.parent / "replays"
    if not directory.is_dir() or directory.is_symlink():
        return result
    with os.scandir(directory) as files:
        for file in islice(files, 201):
            if not re.fullmatch("[0-9a-f]{32}[.]json", file.name):
                continue
            try:
                raw = read_file(directory, file.name, 65536)
                if len(raw) > 65536:
                    continue
                item = json.loads(raw)
                if (
                    item.get("run_id") != root.name
                    or item.get("execution_type") != "replay"
                ):
                    continue
                if n and (
                    item.get("attempt") != n
                    or not digest(item.get("manifest_sha256"))
                    or item["manifest_sha256"] != r.get("manifest_sha256")
                ):
                    continue
                result.append(
                    dict(
                        id=file.name[:-5],
                        match=item.get("matches") is True,
                        status=state(item.get("replayed", {}).get("status")),
                        seconds=number(item.get("duration_seconds")),
                        comparison=label(item.get("comparison"), None),
                    )
                )
            except (ValueError, OSError, AttributeError, RecursionError):
                continue
    return result


def verification(root, r, attempts, selected):
    stages = []
    mapping = requirements(root, r)
    previous = {}
    prior_cases = {}
    for n, a in enumerate([r.get("baseline", {}), *attempts]):
        checks = []
        authority = (
            "Development"
            if r.get("mode") == "development"
            else "Independent acceptance"
        )
        ref = f"attempts/{n:03d}/verification.json" if n else "baseline.json"
        target = digest(a.get("patch_sha256")) if n else digest(r.get("base_commit"))
        inputs = digest(a.get("verification_sha256", r.get("verification_sha256")))
        projects = a.get("project_checks", [])
        if "acceptance" in a or ("checks" in a and not projects):
            checks.append(("Acceptance", authority, a.get("acceptance", a)))
        for c in projects[:64]:
            name = c.get("name")
            source = (
                authority
                if name in ("data", "browser") and (mapping or r.get("runtime_images"))
                else "Repository check"
            )
            checks.append((name, source, c))
        rows = []
        current = {}
        cases = outcomes(a)
        for i, (name, source, c) in enumerate(checks):
            key = (source, name)
            status = state(c.get("status"))
            signature = (
                inputs,
                digest(c.get("check_sha256")),
                c.get("required"),
                digest(a.get("tests_sha256", r.get("tests_sha256"))),
                digest(a.get("verifier_sha256", r.get("verifier_sha256"))),
                a.get("image_id", r.get("image_id")),
                a.get("runtime_images", r.get("runtime_images")),
            )
            change = "Baseline" if n == 0 else "Missing prior evidence"
            if key in previous:
                old, prior = previous[key]
                if not inputs or not target or not name or key in current:
                    change = "Not comparable"
                elif old != signature:
                    change = "Changed check"
                else:
                    change = comparison(prior, status)
                    if (
                        name == "data"
                        and prior_cases
                        and cases
                        and change == "Existing failure"
                    ):
                        if {k for k, v in prior_cases.items() if v == "failed"} != {
                            k for k, v in cases.items() if v == "failed"
                        }:
                            change = "Different failing cases"
            if target:
                current[key] = (signature, status if key not in current else "unknown")
            stats = c.get("checks", {})
            counts = {
                k: number(stats[k])
                for k in ("passed", "failed", "skipped", "error", "total")
                if k in stats
            }
            named = stats.get("cases", {})
            if (
                name == "browser"
                and not named
                and all(isinstance(v, str) for v in stats.values())
            ):
                named = stats
            tests = []
            note = "Aggregate only · no individual report recorded"
            if named:
                tests = [
                    dict(name=label(k), status=state(v))
                    for k, v in islice(named.items(), 100)
                ]
                note = (
                    "Named checks"
                    if len(named) <= 100
                    else "Showing first 100 named checks"
                )
            elif c.get("junit") and (n != selected or not n or i >= 16):
                note = (
                    "Select this attempt to inspect the report"
                    if n != selected
                    else "Report outside inspection limits"
                )
            elif n == selected and n and i < 16:
                tests, note = junit(root, n, i, a, c.get("junit"))
            rows.append(
                dict(
                    name=label(name),
                    source=source,
                    status=status,
                    change=change,
                    seconds=number(c.get("duration_seconds")),
                    counts=counts,
                    tests=tests,
                    note=note,
                    required=c.get("required") is True,
                    ref=ref,
                    executor="Factory verifier",
                )
            )
        for source, name in previous:
            if (source, name) not in current and not any(
                (s, k) == (source, name) for k, s, _ in checks
            ):
                rows.append(
                    dict(
                        name=label(name),
                        source=source,
                        status="unknown",
                        ref=None,
                        note="No corresponding result recorded",
                        change="Missing evidence",
                    )
                )
        previous = current
        prior_cases = cases
        if n:
            for c in r.get("review_probes", []):
                if target and c.get("attempt") == n and c.get("patch_sha256") == target:
                    rows.append(
                        dict(
                            name=label(c.get("stage")),
                            source="Focused check",
                            status=state(c.get("status")),
                            ref=digest(c.get("finding_id")),
                            note="Independent recheck",
                        )
                    )
            for review in r.get("reviews", []):
                if (
                    target
                    and review.get("attempt") == n
                    and review.get("patch_sha256") == target
                ):
                    rows.append(
                        dict(
                            name=label(review.get("mode")),
                            source="AI review",
                            status=state(review.get("verdict") or review.get("status")),
                            ref=label(review.get("review_id")),
                            seconds=number(review.get("duration_seconds")),
                            note="Reviewer observation",
                            executor=label(review.get("provider"), "Reviewer"),
                        )
                    )
        if root.name.startswith("img-"):
            target = digest(r.get("image_id"))
            inputs = digest(r.get("profile_sha256"))
            rows.append(
                dict(
                    name="Final image",
                    source="Standalone image",
                    status=state(r.get("status")),
                    ref=target,
                    note=label(r.get("category")) + " · ineligible for delivery",
                )
            )
        stages.append(
            dict(
                attempt=n,
                target=target,
                profile=inputs,
                status=state(a.get("status")),
                checks=rows,
                requirements=[
                    dict(
                        id=k,
                        title=t,
                        check=label(check, "Mapped · identity withheld")
                        if check
                        else None,
                        status=state(cases.get(check, "unverified")),
                    )
                    for k, t, check in mapping
                ],
            )
        )
    return dict(stages=stages, replays=replays(root, r, selected))
