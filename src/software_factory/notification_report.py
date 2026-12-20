"""A frozen decision, from the same bounded evidence projections as the viewer."""

import hashlib
import html
import json
import re
from collections import Counter
from datetime import datetime

from .ui.summary import BLOCK_REASONS, detail, digest, number, patch, read_file


def sha(data):
    return hashlib.sha256(data).hexdigest()


def decision(run, alias, approved_files=()):
    r = run.report
    key = run.path.name
    if not re.fullmatch("[a-f0-9]{32}", key) or r.get("status") not in (
        "passed",
        "failed",
        "blocked",
    ):
        raise ValueError
    finished = datetime.fromisoformat(r["finished"]).isoformat()
    event = sha(f"{key}/{finished}/{r['status']}/{r.get('resumes', 0)}".encode())
    view = detail(run.db, run.path.parent, key, 0, remote=True)
    n = view["selected"]
    stages = view["verification"]["stages"]
    for stage in stages:
        i = stage["attempt"]
        if i:
            current = (
                view if i == n else detail(run.db, run.path.parent, key, i, remote=True)
            )
            stage.update(
                candidate=current["candidate"],
                changes=current["patch"],
                scope=current["scope"],
                findings=current["findings"],
            )
            if approved_files and i <= len(r["attempts"]):
                names = patch(run.path, r["attempts"][i - 1]).get("files", [])
                stage["approved_files"] = [f for f in names if f in approved_files]
            for item in stage["findings"]:
                if "link" in item:
                    item["verification"] = "unverified"
            stage["checks"] = current["verification"]["stages"][i]["checks"]
        stage["check_totals"] = dict(Counter(c["status"] for c in stage["checks"]))
        for requirement in stage["requirements"]:
            requirement.pop("title", None)
            if not requirement["check"]:
                requirement["check"] = "Unmapped"
    return dict(
        version=1,
        event=event,
        repository=alias,
        run=key,
        attempt=n,
        baseline=view["base"],
        candidate=view["candidate"],
        patch=view["patch_id"],
        verdict=view["status"],
        finished=finished,
        seconds=number(r.get("execution_seconds")),
        reason=view["reason"],
        next_action=view["action"]
        or {
            "blocked": "Inspect prerequisites and review the block before resuming",
            "failed": "Inspect failed checks",
            "passed": "Review the candidate",
        }[view["status"]],
        stages=stages,
        replays=view["verification"]["replays"],
        manifest_sha256=digest(r.get("manifest_sha256")),
        limits="Null values are missing. Empty lists mean no retained observations in the inspected window. Unverified links and project reports confer no authority. Source, unapproved filenames, screenshots and raw artifacts withheld.",
    )


def summary(report, event):
    stage = report["stages"][-1]
    checks = stage["checks"]
    requirements = stage["requirements"]
    title = "Needs attention" if event == "attention" else report["verdict"].upper()
    lines = [
        f"{title} · {report['repository']} · Run {report['run']} · Attempt {report['attempt']}"
    ]
    if event == "attention":
        lines.append("Delivery blocked")
    blocked = report["verdict"] == "blocked"
    if blocked:
        reason = report.get("reason")
        # A stored fallback label may be project-controlled. Only export known categories.
        if reason not in BLOCK_REASONS:
            reason = (
                "Operator intervention required"
                if reason == "operator_required"
                else "Reason unavailable"
            )
        lines.append("Blocker · " + reason)
    for i, check in enumerate(checks, 1):
        if check["status"] in (
            "failed",
            "blocked",
            "error",
            "timeout",
            "changes_requested",
        ):
            prefix = "Verification · " if blocked else ""
            lines.append(f"{prefix}{check['source']} #{i} · {check['status']}")
            break
    seconds = report["seconds"]
    duration = f"{seconds:.1f}s" if seconds is not None else "duration unavailable"
    lines.append(
        "Candidate " + (report["candidate"] or "unavailable")[:12] + " · " + duration
    )
    for source in ("Repository check", "Independent acceptance"):
        items = [c for c in checks if c["source"] == source]
        if items:
            passed = sum(c["status"] == "passed" for c in items)
            lines.append(f"{source} · {passed}/{len(items)} passed")
    if requirements:
        passed = sum(q["status"] == "passed" for q in requirements)
        lines.append(f"Requirements · {passed}/{len(requirements)} verified")
    findings = stage.get("findings", [])
    unresolved = sum(
        f.get("priority") == "P1"
        and f.get("action") == "block"
        and not any(p.get("recheck") == "resolved" for p in f.get("repairs", []))
        for f in findings
    )
    if unresolved:
        lines.append(f"{unresolved} outstanding P1")
    lines.append(
        f"{len(findings)} finding records · {max(report['attempt'] - 1, 0)} subsequent attempts"
    )
    # Chat never interpolates provider, project or arbitrary diagnostic strings.
    lines.append(
        {
            "passed": "Review the candidate.",
            "failed": "Inspect failed checks.",
            "blocked": "Inspect the block before resuming.",
        }[report["verdict"]]
    )
    return "\n".join(lines)


def render(report, provider, event, link=None, limitation=False):
    text = summary(report, event)
    text += "\n" + ("Approved report" if link else "Evidence available locally")
    if limitation:
        text += " · Shared report unavailable"
    if provider == "slack":
        blocks = [
            dict(type="section", text=dict(type="plain_text", text=text, emoji=False))
        ]
        if link:
            blocks.append(
                dict(
                    type="actions",
                    elements=[
                        dict(
                            type="button",
                            text=dict(
                                type="plain_text", text="View verification report"
                            ),
                            url=link,
                            action_id="view_report",
                        )
                    ],
                )
            )
        return dict(
            text=text,
            blocks=blocks,
            mrkdwn=False,
            unfurl_links=False,
            unfurl_media=False,
        )
    card = dict(
        type="AdaptiveCard",
        version="1.4",
        body=[
            dict(
                type="TextBlock",
                text=line,
                wrap=True,
                weight="Bolder" if not i else "Default",
            )
            for i, line in enumerate(text.splitlines())
        ],
    )
    if link:
        card["actions"] = [
            dict(type="Action.OpenUrl", title="View verification report", url=link)
        ]
    return dict(
        type="message",
        attachments=[
            dict(
                contentType="application/vnd.microsoft.card.adaptive",
                contentUrl=None,
                content=card,
            )
        ],
    )


def documents(report):
    def format_value(x):
        if isinstance(x, dict):
            return (
                "<dl>"
                + "".join(
                    "<dt>"
                    + html.escape(k.replace("_", " "))
                    + "</dt><dd>"
                    + format_value(v)
                    + "</dd>"
                    for k, v in x.items()
                )
                + "</dl>"
            )
        if isinstance(x, list):
            return (
                "<ol>"
                + "".join("<li>" + format_value(v) + "</li>" for v in x)
                + "</ol>"
                if x
                else "None recorded"
            )
        return html.escape(str(x)) if x is not None else "Unavailable"

    raw = json.dumps(report, indent=2, sort_keys=True, allow_nan=False).encode()
    page = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Verification report</title><style>body{font:16px/1.5 system-ui;max-width:68rem;margin:auto;padding:1rem;overflow-wrap:anywhere;color:#162239}dt{font-weight:600;color:#345481}dd{margin:0 0 .5rem 1rem}li{border-left:2px solid #cadced;padding-left:.6rem;margin:1rem 0}pre{white-space:pre-wrap}</style><h1>Verification report</h1><pre>'
        + html.escape(summary(report, report["verdict"]))
        + "</pre>"
        + format_value(report)
        + "</html>"
    )
    return raw, page.encode()


def saved(root, event):
    files = [
        read_file(root, f"notifications/{event}/{name}", 8388608)
        for name in ("manifest.json", "report.html")
    ]
    if any(len(data) > 8388608 for data in files):
        raise ValueError
    return files
