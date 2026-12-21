"""Read-only worker observations. Persist summaries, never subprocess data."""

import hashlib
import json
import os
import resource
import sqlite3
import subprocess
import time
from contextlib import closing, suppress
from pathlib import Path


def host():
    fields = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return sum(fields), sum(fields[3:5])


def sample(pid, names):
    root = Path("/proc") / str(pid)
    rss = 0
    with suppress(OSError, ValueError, IndexError):
        rss = int((root / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        if (root / "comm").read_text().strip() == "docker":
            args = (root / "cmdline").read_bytes().split(b"\0")
            if b"--name" in args and b"run" in args:
                names.add(os.fsdecode(args[args.index(b"--name") + 1]))
        for child in (root / f"task/{pid}/children").read_text().split():
            rss += sample(child, names)
    return rss


def containers(names, since):
    ps = subprocess.check_output(
        [
            "docker",
            "ps",
            "-a",
            "--format",
            "{{.Names}}",
            "--filter",
            "label=software-factory.owner",
        ],
        text=True,
        timeout=15,
    )
    live = set()
    peak = 0
    with suppress(OSError, subprocess.SubprocessError):
        rows = subprocess.check_output(
            [
                "docker",
                "events",
                "--since",
                str(int(since)),
                "--until",
                str(time.time()),
                "--filter",
                "type=container",
                "--filter",
                "event=start",
                "--filter",
                "event=die",
                "--format",
                "{{.Action}} {{.Actor.Attributes.name}}",
            ],
            text=True,
            timeout=10,
        )
        for row in rows.splitlines():
            action, _, name = row.partition(" ")
            if name in names:
                if action == "start":
                    live.add(name)
                else:
                    live.discard(name)
                peak = max(peak, len(live))
    return dict(
        container_peak=peak or None,
        orphaned=len(names.intersection(ps.splitlines())),
        observed_containers=len(names),
    )


def child_cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def batch(cli, mode, work, tasks, jobs, case, replay):
    state = work / "state"
    events = {k: [] for k, *_ in tasks}
    names = set()
    files = [(state / k / "events.jsonl").open() for k in events]
    peak_rss = disk = 0
    poll = 0
    cpu = child_cpu()
    total, idle = host()
    since = time.time()
    start = time.monotonic()
    try:
        with cli("worker", *mode, worker=True) as proc:
            while True:
                done = proc.poll() is not None
                elapsed = time.monotonic() - start
                for key, f in zip(events, files, strict=True):
                    for line in f:
                        events[key].append((json.loads(line)["status"], elapsed))
                if done:
                    break
                if elapsed > 600:
                    proc.terminate()
                    raise TimeoutError("Worker deadline")
                peak_rss = max(peak_rss, sample(proc.pid, names))
                if poll % 10 == 0:
                    with suppress(OSError):
                        disk = max(
                            disk,
                            sum(
                                p.stat().st_size for p in work.rglob("*") if p.is_file()
                            ),
                        )
                poll += 1
                time.sleep(0.05)
    finally:
        for f in files:
            f.close()
    end, free = host()
    result = dict(
        seconds=elapsed,
        exit=proc.returncode,
        worker_cpu_pct=100 * (child_cpu() - cpu) / elapsed,
        host_cpu_pct=100 * (1 - (free - idle) / max(1, end - total)),
        peak_rss_mb=peak_rss / 2**20,
        scratch_mb=disk / 2**20,
        **containers(names, since),
    )
    rows = []
    errors = []
    with closing(
        sqlite3.connect(f"file:{state}/tasks.sqlite3?mode=ro", uri=True)
    ) as db:
        for key, expected, path, base in tasks:
            folder = state / key
            report = json.loads(
                db.execute("SELECT report FROM tasks WHERE id=?", (key,)).fetchone()[0]
            )
            if (
                report != json.loads((folder / "report.json").read_text())
                or report["run_id"] != key
                or report["base_commit"] != base
            ):
                errors.append("identity")
            history = events[key]
            times = dict(history)
            status = report["status"]
            if status != expected or status not in times:
                errors.append("outcome")
            attempts = report["attempts"]
            if case == "F" and len(attempts) != [1, 2, 3, 2, 1][len(rows)]:
                errors.append("repair_budget")
            duplicate = sum(s == "running" for s, _ in history) != 1 or len(
                {c["attempt"] for c in report.get("agent_calls", [])}
            ) != len(report.get("agent_calls", []))
            if duplicate:
                errors.append("duplicate")
            digest = report.get("candidate_sha256")
            if digest:
                patch = (folder / "change.patch").read_bytes()
                if (
                    hashlib.sha256(patch).hexdigest() != report["patch_sha256"]
                    or f"+++ b/{path}\n".encode() not in patch
                ):
                    errors.append("patch")
                if (
                    report.get("manifest_sha256")
                    != hashlib.sha256(
                        (folder / "manifest.json").read_bytes()
                    ).hexdigest()
                ):
                    errors.append("manifest")
            elif expected == "passed":
                errors.append("candidate")
            if case in ("I", "H") and not any(
                r["mode"] == "enforced" and r["verdict"] == "passed"
                for r in report.get("reviews", [])
            ):
                errors.append("review")
            if case == "H":
                mark = time.monotonic()
                preview = json.loads(
                    cli(
                        "draft", key, "--target", "example/benchmark", "--base", "trunk"
                    )
                )
                result["preview_s"] = time.monotonic() - mark
                if preview["candidate"] != digest or preview["authorized"]:
                    errors.append("preview")
            matched = None
            if replay and status in ("passed", "failed") and digest:
                matched = json.loads(cli("replay", key, success=(0, 1)))["matches"]
                if not matched:
                    errors.append("replay")
            a, b = times.get("running", 0), times.get(status, elapsed)
            rows.append(
                dict(
                    run_id=key,
                    status=status,
                    base=base,
                    candidate=digest,
                    queue_s=a,
                    provider_usage=None,
                    after_attempt_s=b - times["attempt_finished"]
                    if "attempt_finished" in times
                    else None,
                    end_s=b,
                    active_s=b - a,
                    workspace_to_baseline_s=times["checking_baseline"] - a
                    if "checking_baseline" in times
                    else None,
                    baseline_s=report.get("baseline", {}).get("duration_seconds"),
                    calls=len(report.get("agent_calls", [])),
                    reviews=len(report.get("reviews", [])),
                    generation_s=sum(
                        c["duration_seconds"] for c in report.get("agent_calls", [])
                    ),
                    verification_s=sum(t.get("duration_seconds", 0) for t in attempts),
                    review_s=sum(
                        t["duration_seconds"] for t in report.get("reviews", [])
                    ),
                    repair_attempt_s=sum(t["attempt_seconds"] for t in attempts[1:]),
                    repairs=max(0, len(attempts) - 1),
                    failed_checks=sum(t["status"] == "failed" for t in attempts),
                    checks=len(attempts),
                    duplicate=duplicate,
                    replay=matched,
                )
            )
    if case == "D":
        for i, j in [(0, 1), (1, 2)]:
            if rows[j]["queue_s"] < rows[i]["end_s"]:
                errors.append("conflict")
        result["conflict_overlap_wait_s"] = (
            sum(r["active_s"] for r in rows[:2]) if jobs > 1 else None
        )
    if case in ("B", "C", "I") and len({r["candidate"] for r in rows}) != len(rows):
        errors.append("isolation")
    active = peak = busy = prev = 0
    for t, x in sorted(
        (r[field], sign)
        for r in rows
        for field, sign in (("queue_s", 1), ("end_s", -1))
    ):
        if active:
            busy += t - prev
        active += x
        peak = max(peak, active)
        prev = t
    if peak > jobs or result["orphaned"] or proc.returncode:
        errors.append("worker")
    n = len(rows)
    passed = sum(r["status"] == "passed" for r in rows)
    result.update(
        submitted=n,
        completed=sum(r["status"] in ("passed", "failed", "blocked") for r in rows),
        passed=passed,
        verified_per_hour=3600 * passed / elapsed,
        peak=peak,
        utilization=sum(r["active_s"] for r in rows) / (elapsed * jobs),
        outside_active_s=elapsed - busy,
        initial_dispatch_s=rows[0]["queue_s"],
        tail_s=elapsed - max(r["end_s"] for r in rows),
        implementation_calls=sum(r["calls"] for r in rows),
        reviewer_calls=sum(r["reviews"] for r in rows),
        duplicate_tasks=sum(r["duplicate"] for r in rows),
        replays=sum(r["replay"] is not None for r in rows),
        replay_matches=sum(r["replay"] is True for r in rows),
        first_pass=sum(r["status"] == "passed" and not r["repairs"] for r in rows) / n,
        final_pass=passed / n,
        blocked=sum(r["status"] == "blocked" for r in rows) / n,
        failed_check_rate=sum(r["failed_checks"] for r in rows)
        / max(1, sum(r["checks"] for r in rows)),
        avg_repairs=sum(r["repairs"] for r in rows) / n,
        queue_s=sum(r["queue_s"] for r in rows) / n,
        latency_s=sum(r["end_s"] for r in rows) / n,
        tasks=rows,
        errors=errors,
    )
    return result
