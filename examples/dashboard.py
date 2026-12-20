"""Scripted visibility examples in an ephemeral, isolated Factory home."""

import argparse
import hashlib
import json
import tempfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from software_factory.artifacts import Preparation, Run, connect
from software_factory.ui import serve


def sha(data):
    return hashlib.sha256(data).hexdigest()


def populate(out, count=60):
    start = datetime.now(UTC)

    def time(offset):
        return (start - timedelta(seconds=offset)).isoformat()

    for outcome, stage, reason in (
        ("blocked", "lock", "lock_rejected"),
        ("success", "receipt", "prepared"),
    ):
        Preparation(stage=stage).save(
            out, out / "demo", "a" * 64, "pip", outcome, reason
        )
    with closing(connect(out)) as db:
        for i in reversed(range(count)):
            run = Run(out, db)
            status = (
                "running",
                "verifying",
                "running",
                "queued",
                "blocked",
                "passed",
                "failed",
                "passed",
            )[min(i, 4 + i % 4)]
            r = run.report
            r.update(
                status=status,
                task_id=[
                    "Validate invoice totals",
                    "Normalize event timestamps",
                    "Check tax rounding",
                    "Replay duplicate events",
                    "Enforce currency precision",
                    "Correct discount totals",
                    "Reject empty batches",
                    "Preserve source order",
                ][min(i, 4 + i % 4)],
                repo="/demo/"
                + ("event-stream" if i in (1, 3) or i > 5 and i % 2 == 0 else "ledger"),
                branch="main",
                agent="fixture-b" if i == 1 else "fixture-a",
                execution_type="scripted",
                base_commit=sha(str(i).encode())[:40],
                verification_sha256="b" * 64,
                submitted=time(i * 70 + 100),
                execution_seconds=12 + i * 3,
            )
            if i == 3:
                run.event("queued")
            if i == 3 or i > 5:
                run.save()
                continue
            spec = b"## R1 \xe2\x80\x94 Round totals once\n## R2 \xe2\x80\x94 Preserve cents\n## R3 \xe2\x80\x94 Audit trail\n"
            (run.path / "spec.md").write_bytes(spec)
            r.update(
                extra_inputs={"spec.md": sha(spec)},
                requirements={
                    "requirements": [
                        dict(id="R1", check_id="round"),
                        dict(id="R2", check_id="precision"),
                    ]
                },
                baseline=dict(
                    status="failed",
                    project_checks=[
                        dict(
                            name="data",
                            status="failed",
                            checks={
                                "cases": {"round": "failed", "precision": "failed"}
                            },
                        )
                    ],
                ),
                agent_calls=[],
            )
            events = []
            for n in range(1, 3 if i == 5 else 2):
                inv = f"{n:032x}"
                r["agent_calls"].append(
                    dict(
                        attempt=n,
                        invocation=inv,
                        started=time(110 - 30 * n),
                        finished=time(100 - 30 * n) if i >= 3 else None,
                        status="completed" if i >= 3 else "running",
                        duration_seconds=10 if i >= 3 else None,
                    )
                )
                events.append(
                    dict(
                        time=time(110 - 30 * n),
                        status="generating",
                        attempt=n,
                        invocation=inv,
                    )
                )

                def add(
                    kind, agent, action, result, *, events=events, n=n, inv=inv, **kw
                ):
                    events.append(
                        dict(
                            time=time(108 - 30 * n - len(events)),
                            status="activity",
                            attempt=n,
                            invocation=inv,
                            event_id=str(len(events)),
                            kind=kind,
                            agent_id=agent,
                            action=action,
                            result=result,
                            **kw,
                        )
                    )

                if i != 1:
                    live = i in (0, 2)
                    for name, owner, action in [
                        ("root", None, "implementation"),
                        ("checks", "root", "verification"),
                        ("audit", "checks", "analysis"),
                        ("plan", "root", "planning"),
                    ]:
                        add(
                            "agent",
                            name,
                            action,
                            "waiting"
                            if live and name == "audit"
                            else "running"
                            if live and name != "plan"
                            else "completed",
                            parent_id=owner,
                            depends_on="checks" if live and name == "audit" else None,
                            duration_seconds=4,
                        )
                    add(
                        "tool",
                        "checks",
                        "search",
                        "completed",
                        call_id="lookup",
                        started=time(75),
                        finished=time(73),
                        duration_seconds=2,
                        approval="approved",
                    )
                    add("retry", "checks", "retry", "completed", retry=1)
                    events.append(events[-1])
                    add("test", "checks", "test", "passed")
                if i < 3:
                    continue
                folder = run.path / f"attempts/{n:03}/evidence"
                folder.mkdir(parents=True)
                patch = f"diff --git a/ledger.py b/ledger.py\n--- a/ledger.py\n+++ b/ledger.py\n@@ -1,2 +1,2 @@\n def total(lines):\n-    return int(sum(lines))\n+    return round(sum(lines), {n})\n".encode()
                (folder.parent / "change.patch").write_bytes(patch)
                raw = b'<testsuite><testcase name="sum[USD]" time=".2"/><testcase name="tax" time=".1" retry="1"/><testcase name="optional"><skipped/></testcase></testsuite>'
                (folder / "check-0.xml").write_bytes(raw)
                binding = dict(
                    run_id=r["run_id"],
                    attempt=n,
                    index=0,
                    patch_sha256=sha(patch),
                    sha256=sha(raw),
                )
                checks = [
                    dict(
                        name="unit",
                        status="passed",
                        checks={"passed": 2, "skipped": 1},
                        junit=binding,
                    ),
                    dict(name="lint", status="passed"),
                    dict(
                        name="integration",
                        status="passed",
                        junit=dict(binding, index=2),
                    ),
                    dict(
                        name="compatibility",
                        status="passed",
                        junit=dict(binding, index=3, patch_sha256="f" * 64),
                    ),
                ]
                result = "passed" if n == 2 else "failed"
                checks.append(
                    dict(
                        name="data",
                        status=result,
                        checks={"cases": {"round": "passed", "precision": result}},
                    )
                )
                r["attempts"].append(
                    dict(
                        number=n,
                        scope="Allowed paths checked",
                        status=result,
                        attempt_seconds=15,
                        patch_sha256=sha(patch),
                        candidate_sha256=sha(patch + b"tree"),
                        project_checks=checks,
                    )
                )
                events.append(
                    dict(
                        time=time(90 - 30 * n),
                        status="attempt_finished",
                        attempt=n,
                        result=result,
                    )
                )
            if i == 4:
                r["failure_class"] = "acceptance_failed"
            (run.path / "events.jsonl").write_text(
                "".join(json.dumps(e) + "\n" for e in events)
            )
            run.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lan", action="store_true", help="Use the private LAN profile"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        populate(Path(directory))
        if args.lan:
            from software_factory.ui.lan import share

            try:
                share(Path(directory), None, None)
            except (ValueError, OSError) as exc:
                parser.error(str(exc))
        else:
            serve(Path(directory), 0, None)
