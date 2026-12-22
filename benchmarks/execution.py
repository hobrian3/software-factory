"""Run offline comparisons in private scratch space, independently of delivery state."""

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import pstats
import random
import re
import sqlite3
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import uuid
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

from observe import batch
from workloads import MATRIX, MODES, git, queue, setup

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 1


def stamp():
    return datetime.now(UTC).isoformat()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tool(*args, **kwargs):
    return subprocess.check_output(
        args, stderr=subprocess.DEVNULL, text=True, timeout=180, **kwargs
    ).strip()


def install(root, version, ref, house):
    folder = root / version
    folder.mkdir()
    source = folder / "src"
    source.mkdir()
    env = dict(os.environ)
    if not ref:
        (folder / "objects").mkdir()
        env.update(
            GIT_OBJECT_DIRECTORY=str(folder / "objects"),
            GIT_ALTERNATE_OBJECT_DIRECTORIES=git(
                ROOT, "rev-parse", "--path-format=absolute", "--git-path", "objects"
            ),
            GIT_INDEX_FILE=str(folder / "index"),
        )
        tool("git", "read-tree", "HEAD", cwd=ROOT, env=env)
        tool("git", "add", "-A", cwd=ROOT, env=env)
        tree = tool("git", "write-tree", cwd=ROOT, env=env)
    else:
        tree = git(ROOT, "rev-parse", ref + "^{tree}")
    commit = git(ROOT, "rev-parse", (ref or "HEAD") + "^{commit}")
    tool("git", "archive", "-o", folder / "tree.tar", tree, cwd=ROOT, env=env)
    with tarfile.open(folder / "tree.tar") as archive:
        archive.extractall(source, filter="data")
    tool("uv", "build", "--wheel", "--offline", cwd=source)
    (wheel,) = (source / "dist").glob("*.whl")
    python = folder / "venv/bin/python"
    tool("uv", "venv", "--offline", "--python", sys.executable, folder / "venv")
    options = ["--no-index", "--find-links", house] if house else []
    tool("uv", "pip", "install", "--offline", "--python", python, *options, wheel)
    actual = tool(
        python,
        "-I",
        "-c",
        "import importlib.metadata as m;print(m.version('software-factory'))",
    )
    if actual != version:
        raise ValueError("Unexpected wheel version")
    return (
        dict(
            version=actual,
            commit=commit,
            tree=tree,
            wheel_sha256=digest(wheel),
            packages=tool(
                "uv",
                "pip",
                "list",
                "--offline",
                "--python",
                python,
                "--format",
                "freeze",
            ).splitlines(),
        ),
        python.with_name("factory"),
        source,
    )


def machine(tags):
    info = {
        line.split(":")[0]: int(line.split()[1])
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith(("MemTotal:", "MemAvailable:"))
    }
    info.update(
        cpu=len(os.sched_getaffinity(0)),
        architecture=platform.machine(),
        python=platform.python_version(),
        docker=tool("docker", "version", "--format", "{{.Server.Version}}"),
        images={
            tag: tool("docker", "image", "inspect", "--format", "{{.Id}}", tag)
            for tag in tags
        },
    )
    return info


def history(path):
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,started TEXT,metadata TEXT);
    CREATE TABLE IF NOT EXISTS samples(session TEXT,scenario TEXT,mode TEXT,iteration INTEGER,started TEXT,result TEXT,
    PRIMARY KEY(session,scenario,mode,iteration));""")
    return db


def measure(db, session, case, mode, i, fn):
    start = stamp()
    tick = time.monotonic()
    with db:
        db.execute(
            "INSERT INTO samples VALUES(?,?,?,?,?,?)",
            (session, case, mode, i, start, json.dumps(dict(errors=["interrupted"]))),
        )
    try:
        result = fn()
    except Exception as error:
        result = dict(errors=[type(error).__name__], seconds=time.monotonic() - tick)
    with db:
        db.execute(
            "UPDATE samples SET result=? WHERE session=? AND scenario=? AND mode=? AND iteration=?",
            (json.dumps(result), session, case, mode, i),
        )
    print(
        case, mode, i, round(result["seconds"], 2), result["errors"] or "ok", flush=True
    )
    return result


def component(case, source, exe, folder):
    # These are explicitly named fault-injection tests, outside throughput measurements.
    tests = {
        "barrier": [
            "test_parallel.py::test_same_repository_pinned_independent_deliveries"
        ],
        "scheduler": [
            "test_parallel.py::test_four_slots_across_repositories",
            "test_parallel.py::test_per_repository_fairness",
        ],
        "recovery": [
            "test_parallel.py::test_coordinator_exit_and_locks",
            "test_parallel.py::test_competing_workers",
            "test_parallel.py::test_abandoned_claim_and_ambiguous_repair",
            "test_queue.py::test_transient_timeout",
            "evaluation/test_review.py::test_parallel_interrupted_authorized_dispatch",
        ],
        "publication": [
            "test_drafts.py::test_preview_and_opt_in",
            "test_drafts.py::test_stale_base",
            "test_drafts.py::test_conflicting_branch_and_uncertain_commit",
            "test_drafts.py::test_reconcile_without_retrying_writes",
            "test_drafts.py::test_reconciliation_keeps_rejected_identity_uncertain",
        ],
    }[case]
    xml = folder / "component.xml"
    tick = time.monotonic()
    p = subprocess.run(
        [
            exe.with_name("python"),
            "-I",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "--junitxml",
            xml,
            *["tests/" + s for s in tests],
        ],
        cwd=source,
        timeout=360,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    durations = {
        t.get("name"): float(t.get("time"))
        for t in ElementTree.parse(xml).iter("testcase")
        if t.find("skipped") is None
        and t.find("failure") is None
        and t.find("error") is None
    }
    return dict(
        seconds=time.monotonic() - tick,
        cases=durations,
        errors=["component"] if p.returncode or len(durations) < len(tests) else [],
    )


def phases(path):
    # Keep only aggregate times from this additional instrumented run.
    times = {}
    for (file, _, name), (_, calls, own, total, _) in pstats.Stats(
        str(path)
    ).stats.items():
        if (
            (Path(file).name, name)
            in {
                ("workspace.py", "git"),
                ("artifacts.py", "write"),
                ("artifacts.py", "save"),
                ("worker.py", "drain"),
                ("worker.py", "waiting"),
                ("worker.py", "execute"),
                ("__init__.py", "verify"),
                ("tempfile.py", "cleanup"),
            }
            or "sqlite3.Connection" in name
            or "fcntl.flock" in name
        ):
            key = Path(file).name + "." + name
            times[key] = dict(calls=calls, self_s=own, inclusive_s=total)
    return times


def execute(case, mode, root, tools, iteration):
    exe, source = tools
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        scratch = work / "scratch"
        scratch.mkdir()
        env = {
            **os.environ,
            "FACTORY_HOME": str(work / "state"),
            "TMPDIR": str(scratch),
        }

        def cli(*args, worker=False, success=(0,)):
            command = [exe, *args]
            if worker and case == "profile":
                command = [
                    exe.with_name("python"),
                    "-I",
                    "-m",
                    "cProfile",
                    "-o",
                    work / "stats",
                    *command,
                ]
            if worker:
                return subprocess.Popen(
                    command,
                    env=env,
                    cwd=work,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            call = subprocess.run(
                command, env=env, cwd=work, capture_output=True, text=True, timeout=180
            )
            if call.returncode not in success:
                raise RuntimeError("CLI failed")
            return call.stdout

        if mode == "probe":
            return component(case, source, exe, work)
        tasks = queue("A" if case == "profile" else case, root, source, work, cli)
        flags = MODES[mode]
        result = batch(
            cli,
            flags,
            work,
            tasks,
            int(flags[1]) if flags else 1,
            case,
            iteration == 1 and case != "profile",
        )
        if case == "profile":
            result["profile"] = phases(work / "stats")
        return result


def finite_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def sample_duration(sample):
    value = sample.get("seconds")
    return finite_number(value) and value > 0


def comparable_outcome(group):
    fields = ("submitted", "completed", "passed")
    signature = None
    for sample in group:
        if not isinstance(sample, dict) or sample.get("errors") != []:
            return None, "Missing or unsuccessful sample"
        if not sample_duration(sample):
            return None, "Missing or invalid sample duration"
        counts = tuple(sample.get(key) for key in fields)
        if any(type(value) is not int or value < 0 for value in counts):
            return None, "Missing or invalid outcome counts"
        submitted, completed, passed = counts
        blocked = sample.get("blocked")
        # The worker records a rate. Earlier fixtures also use integer counts.
        if type(blocked) is float and 0 <= blocked <= 1 and submitted:
            try:
                count = round(blocked * submitted)
            except OverflowError:
                return None, "Invalid blocked rate"
            if count / submitted != blocked:
                return None, "Invalid blocked rate"
            blocked = count
        if type(blocked) is not int or blocked < 0:
            return None, "Missing or invalid outcome counts"
        counts += (blocked,)
        if not (
            submitted == completed and 0 < completed and passed + blocked <= completed
        ):
            return None, "Incomplete or invalid outcomes"
        if signature is not None and signature != counts:
            return None, "Inconsistent outcomes across samples"
        signature = counts
    return signature, None


def json_diagnostics(value):
    if isinstance(value, dict):
        return {key: json_diagnostics(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_diagnostics(item) for item in value]
    if type(value) is float and not math.isfinite(value):
        return {"nonfinite_number": repr(value)}
    return value


def decode_sample(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {"invalid_sample_json": raw}


def summarize(samples):
    summaries = {}
    for case, mode, i, r in samples:
        if i > 0:
            summaries.setdefault((case, mode), []).append(r)
    rows = []
    for (case, mode), group in summaries.items():
        valid = [
            r
            for r in group
            if isinstance(r, dict) and r.get("errors") == [] and sample_duration(r)
        ]
        outcome, gap = comparable_outcome(group)
        row = dict(
            scenario=case,
            mode=mode,
            n=len(valid),
            errors=len(group) - len(valid),
            outcomes=outcome,
        )
        if gap:
            row["comparison_gap"] = gap
        if valid:
            durations = [r["seconds"] for r in valid]
            row.update(min_s=min(durations), max_s=max(durations))
            outcome_fields = {"submitted", "completed", "passed", "blocked"}
            measured = (
                "seconds submitted completed passed blocked exit worker_cpu_pct host_cpu_pct "
                "peak_rss_mb scratch_mb container_peak orphaned conflict_overlap_wait_s "
                "verified_per_hour peak utilization outside_active_s initial_dispatch_s tail_s "
                "implementation_calls reviewer_calls duplicate_tasks replays replay_matches "
                "first_pass final_pass failed_check_rate avg_repairs queue_s latency_s"
            ).split()
            for key in measured:
                value = valid[0].get(key)
                values = [sample.get(key) for sample in valid]
                if key == "blocked" and outcome is not None:
                    row[key] = outcome[3] / outcome[0]
                    continue
                if (gap and key in outcome_fields) or not finite_number(value):
                    continue
                if all(finite_number(item) for item in values):
                    try:
                        median = statistics.median(values)
                    except OverflowError:
                        continue
                    if finite_number(median):
                        row[key] = median
            if "seconds" not in row:
                row.update(outcomes=None, comparison_gap="Duration median out of range")
        rows.append(row)
    for row in rows:
        case, mode = row["scenario"], row["mode"]
        if mode == "probe" or case == "profile" or row["errors"] or not row["n"]:
            continue
        for ref in ("stable", "default"):
            base = next(
                (b for b in rows if b["scenario"] == case and b["mode"] == ref), None
            )
            if (
                base
                and row["outcomes"] is not None
                and base["outcomes"] == row["outcomes"]
            ):
                try:
                    speed = base["seconds"] / row["seconds"]
                except OverflowError:
                    continue
                if not finite_number(speed) or speed <= 0:
                    continue
                row["speedup_" + ref] = speed
                if ref == "default":
                    row["efficiency"] = speed / (
                        int(MODES[mode][1]) if MODES[mode] else 1
                    )
                elif case == "A":
                    regression = (1 / speed - 1) * 100
                    if finite_number(regression):
                        row["regression_pct"] = regression
    return sorted(rows, key=lambda r: (r["scenario"], r["mode"]))


def report(db, folder, session, compare=None):
    folder.mkdir(exist_ok=True)

    def load(key):
        meta = json.loads(
            db.execute("SELECT metadata FROM sessions WHERE id=?", (key,)).fetchone()[0]
        )
        samples = [
            (a, b, i, decode_sample(r))
            for a, b, i, r in db.execute(
                "SELECT scenario,mode,iteration,result FROM samples WHERE session=?",
                (key,),
            )
        ]
        started = db.execute(
            "SELECT started FROM sessions WHERE id=?", (key,)
        ).fetchone()[0]
        return dict(
            id=key,
            started=started,
            metadata=meta,
            samples=samples,
            summary=summarize(samples),
        )

    data = load(session)
    rows = data["summary"]
    if compare:
        before = load(compare)
        if before["metadata"]["compatibility"] != data["metadata"]["compatibility"]:
            raise ValueError("Incompatible machine, inputs or methodology")
        for row in rows:
            for b in before["summary"]:
                if (
                    b["scenario"] == row["scenario"]
                    and b["mode"] == row["mode"]
                    and not b["errors"]
                    and not row["errors"]
                    and row["outcomes"] is not None
                    and b["outcomes"] == row["outcomes"]
                ):
                    try:
                        change = 100 * (row["seconds"] / b["seconds"] - 1)
                    except OverflowError:
                        continue
                    if finite_number(change):
                        row["change_pct"] = change
        data["previous"] = compare
    (folder / "results.json").write_text(
        json.dumps(json_diagnostics(data), indent=2, allow_nan=False)
    )
    with (folder / "results.csv").open("w") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for row in rows for k in row))
        )
        writer.writeheader()
        writer.writerows(rows)
    columns = "scenario mode n errors min_s seconds max_s verified_per_hour queue_s latency_s peak utilization worker_cpu_pct peak_rss_mb container_peak final_pass speedup_default efficiency regression_pct change_pct".split()
    lines = [
        "# Execution benchmark " + session,
        "",
        "Warm-cache medians. Iteration zero excluded. Probe rows include test setup. See JSON for failures and individual tasks.",
        "",
        "| " + " | ".join(columns) + " |",
        "|" + "---|" * len(columns),
    ]

    def fmt(value):
        return f"{value:.3f}" if type(value) is float else str(value)

    for row in rows:
        lines.append("| " + " | ".join(fmt(row.get(k, "—")) for k in columns) + " |")
    lines += ["", "## Observations", "", *data["metadata"]["limitations"]]
    for r in rows:
        if gap := r.get("comparison_gap"):
            if r["mode"] != "probe":
                lines.append(f"- {r['scenario']} {r['mode']}: {gap}.")
        if r["errors"] or max(r.get("regression_pct", 0), r.get("change_pct", 0)) > 0:
            lines.append(
                f"- Inspect {r['scenario']} {r['mode']} for invalid samples or increased median latency."
            )
    (folder / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def compare_sessions(db, home, sessions, parser):
    ids = (
        sessions
        or [
            v[0]
            for v in db.execute("SELECT id FROM sessions ORDER BY started DESC LIMIT 2")
        ][::-1]
    )
    if not 1 <= len(ids) <= 2 or any(len(s) != 32 or not s.isalnum() for s in ids):
        parser.error("Provide one or two session IDs")
    report(db, home / ("-".join(ids)), ids[-1], ids[0] if len(ids) == 2 else None)


def selected_scenarios(args, parser):
    scenarios = args.scenarios
    if scenarios is None:
        scenarios = "ABCDEFGHI" if args.full else "ABCD"
    if args.profile and "A" not in scenarios:
        parser.error("--profile requires A")
    if not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", args.baseline):
        parser.error("Specify a trusted release tag such as v0.16.0")
    if not scenarios or any(s not in MATRIX for s in scenarios):
        parser.error("Choose A through I")
    return scenarios


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--quick", action="store_true")
    modes.add_argument("--full", action="store_true")
    modes.add_argument("--compare", nargs="*", metavar="SESSION")
    parser.add_argument(
        "--scenarios", help="Default ABCD for quick, A through I for full"
    )
    parser.add_argument(
        "--baseline", default="v0.16.0", help="Trusted local stable tag for A and I"
    )
    parser.add_argument(
        "--profile", action="store_true", help="Include CPU profiles with A"
    )
    parser.add_argument(
        "--probes", action="store_true", help="Also time selected correctness controls"
    )
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--self-ref", default="HEAD")
    args = parser.parse_args()
    os.umask(0o077)
    home = (
        Path(
            os.environ.get(
                "FACTORY_HOME",
                Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
                / "software-factory",
            )
        ).resolve()
        / "benchmarks"
    )
    if home.is_relative_to(ROOT):
        parser.error("Select a private FACTORY_HOME outside the source checkout")
    home.mkdir(parents=True, exist_ok=True)
    db = history(home / "history.sqlite3")
    if args.compare is not None:
        return compare_sessions(db, home, args.compare, parser)
    scenarios = selected_scenarios(args, parser)
    session = uuid.uuid4().hex
    print("Session", session, flush=True)
    folder = home / session
    folder.mkdir()
    failures = 0
    house = args.wheelhouse.resolve() if args.wheelhouse else None
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        os.chdir(root)
        keep = {
            k: os.environ[k]
            for k in ("PATH", "HOME", "UV_CACHE_DIR", "DOCKER_HOST", "XDG_RUNTIME_DIR")
            if k in os.environ
        }
        os.environ.clear()
        os.environ.update(
            keep,
            FACTORY_UPDATE_CHECK="0",
            FACTORY_OFFLINE="1",
            UV_OFFLINE="1",
            UV_PYTHON_DOWNLOADS="never",
            FACTORY_HOME=str(root / "probe"),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL="/dev/null",
            XDG_CONFIG_HOME=str(root / "private"),
            GIT_AUTHOR_DATE="2020-01-01T00:00:00Z",
            GIT_COMMITTER_DATE="2020-01-01T00:00:00Z",
        )
        version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
            "version"
        ]
        tags = ["python:3.12-slim"]
        revision = None
        if "I" in scenarios:
            tags.append(f"software-factory-self:{version}")
            revision = git(
                ROOT,
                "rev-parse",
                "--verify",
                "--end-of-options",
                args.self_ref + "^{commit}",
            )
        host = machine(tags)
        baseline = old = None
        if any("stable" in MATRIX[case] for case in scenarios):
            if args.baseline == "v" + version:
                parser.error("Select a distinct stable baseline")
            baseline, old, _ = install(
                root, args.baseline[1:], "refs/tags/" + args.baseline, house
            )
        candidate, new, source = install(root, version, None, house)
        setup(root, source, ROOT, revision, scenarios)
        cap = min(4, host["cpu"], host["MemAvailable"] // (1024 * 1024))
        if not cap:
            raise RuntimeError("Insufficient available memory for the benchmark")
        limitations = [
            "- --jobs 4 --per-repo 4 unsupported. Per-repository limit is two.",
            "- Scripted delivery, warm images. No live cost data. Probe timings are separate from delivery rates.",
        ]
        signature = hashlib.sha256()
        for name in ("benchmarks", "examples/events", "tests"):
            for path in sorted((source / name).rglob("*")):
                if path.is_file():
                    signature.update(path.read_bytes())
        compatibility = dict(
            schema=SCHEMA,
            workload=signature.hexdigest(),
            self_ref=revision,
            machine={k: v for k, v in host.items() if k != "MemAvailable"},
            baseline=baseline["wheel_sha256"] if baseline else None,
        )
        plan = {}
        for case in dict.fromkeys(scenarios):
            for mode in MATRIX[case]:
                if (int(MODES[mode][1]) if MODES[mode] else 1) <= cap:
                    plan[case, mode] = (10 if case == "A" else 5) if args.full else 1
                else:
                    limitations.append(f"- Insufficient capacity for {case} {mode}")
        if args.profile:
            plan["profile", "stable"] = plan["profile", "default"] = 1
        if args.probes and cap >= 4:
            for case, probe in [
                ("C", "barrier"),
                ("D", "scheduler"),
                ("G", "recovery"),
                ("H", "publication"),
            ]:
                if case in scenarios:
                    plan[probe, "probe"] = 5 if args.full else 1
        meta = dict(
            schema=SCHEMA,
            baseline=baseline,
            candidate=candidate,
            host=host,
            compatibility=compatibility,
            limitations=limitations,
        )
        with db:
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (session, stamp(), json.dumps(meta)),
            )
        rng = random.Random(10)
        try:
            for i in range(max(plan.values()) + 1):
                entries = [k for k, n in plan.items() if i <= n]
                rng.shuffle(entries)
                for case, mode in entries:
                    exe = old if mode == "stable" else new
                    result = measure(
                        db,
                        session,
                        case,
                        mode,
                        i,
                        lambda c=case, m=mode, x=exe, j=i: execute(
                            c, m, root, (x, source), j
                        ),
                    )
                    failures += bool(result["errors"])
        finally:
            report(db, folder, session)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
