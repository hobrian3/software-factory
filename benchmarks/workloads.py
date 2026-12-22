"""Synthetic, offline delivery workloads. No imports from the target checkout."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time

MODES = {
    "stable": (),
    "default": (),
    "one": ("--jobs", "1"),
    "two": ("--jobs", "2"),
    "four": ("--jobs", "4"),
    "two-shared": ("--jobs", "2", "--per-repo", "2"),
    "four-shared": ("--jobs", "4", "--per-repo", "2"),
}
MATRIX = {
    "A": ["stable", "default", "one", "two"],
    "B": ["default", "two", "four"],
    "C": ["default", "two-shared", "four-shared"],
    "D": ["default", "four-shared"],
    "E": ["default", "four"],
    "F": ["default", "four"],
    "G": ["two"],
    "H": ["default"],
    "I": ["stable", "default", "four-shared"],
}


def git(path, *args):
    return (
        subprocess.check_output(
            ["git", *args], cwd=path, stderr=subprocess.DEVNULL, timeout=60
        )
        .decode()
        .strip()
    )


def setup(root, source, repo, revision, scenarios):
    ex = source / "examples/events"
    counts = dict(A=2, B=4, C=1, D=1, E=4, F=4, G=3, H=1, I=0)
    count = max(counts[case] for case in scenarios)
    for n in range(count):
        target = root / str(n)
        shutil.copytree(ex / "repo", target)
        for i in range(8):
            shutil.copy(target / "processor.py", target / f"item{i}.py")
        git(target, "init", "-q")
        git(target, "add", ".")
        git(
            target,
            "-c",
            "user.name=Benchmark",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "fixture",
        )
        git(
            target,
            "remote",
            "add",
            "origin",
            "https://github.com/example/benchmark.git",
        )
    if set(scenarios) & {"A", "D"}:
        git(root / "0", "worktree", "add", "--detach", str(root / "linked"), "HEAD")
    if "I" not in scenarios:
        return
    git(root, "clone", "--no-local", "--no-checkout", str(repo), "self")
    git(root / "self", "checkout", "--detach", revision)
    subprocess.run(
        [
            sys.executable,
            "-I",
            source / "benchmarks/self/fixtures.py",
            root / "self",
            root / "self-proposals",
        ],
        check=True,
        timeout=30,
    )


def delayed(path, content, seconds):
    # A FIFO adds deterministic provider latency without changing the agent.
    os.mkfifo(path)

    def send():
        with path.open("wb") as pipe:
            time.sleep(seconds)
            pipe.write(content)

    threading.Thread(target=send, daemon=True).start()


def queue(case, root, source, work, cli):
    ex = source / "examples/events"
    blank = (ex / "task.toml").read_text()
    verification = (
        (ex / "verification.toml")
        .read_text()
        .replace("acceptance/test_events.py", str(ex / "acceptance/test_events.py"))
    )
    good, bad = [(ex / f"fixtures/{n}.json").read_text() for n in (2, 1)]
    tasks = []
    for i in range(
        {"A": 3, "B": 8, "C": 8, "D": 4, "E": 6, "F": 5, "G": 3, "H": 1, "I": 3}[case]
    ):
        folder = work / f"inputs-{i}"
        folder.mkdir()
        repo = root / str(i % 4)
        path = f"item{i}.py"
        opts = []
        expected = "passed"
        context = ""
        if case == "A":
            repo = root / ["0", "linked", "1"][i]
            path = "processor.py"
        elif case == "C":
            repo = root / "0"
        elif case == "D":
            repo = root / ["0", "linked", "0", "linked"][i]
            if i == 1:
                path = "item0.py"
            if i == 2:
                context = '\ncontext=["item0.py"]\n'
        task = folder / "task.toml"
        profile = folder / "verification.toml"
        task.write_text(blank.replace("processor.py", path) + context)
        profile.write_text(verification.replace("processor.py", path))
        proposals = [good]
        fixtures = folder
        if case == "F":
            other = bad.replace(
                "import json", "# second failing variant\\nimport json", 1
            )
            proposals = [[good], [bad, good], [bad, other, good], [bad, other], [good]][
                i
            ]
            if i == 3:
                expected = "failed"
            if i == 4:
                expected = "blocked"
                record = dict(
                    schema_version=1,
                    verdict="changes_requested",
                    summary="Benchmark finding",
                    findings=[
                        dict(
                            category="correctness",
                            severity="critical",
                            file=path,
                            line=1,
                            description="Control finding",
                            evidence="Scripted regression",
                            recommendation="Inspect",
                            suggested_test="Add control",
                        )
                    ],
                )
                (folder / "reviews").mkdir()
                (folder / "reviews/1.json").write_text(json.dumps(record))
                opts = ["--review", "enforced", "--review-fixtures", folder / "reviews"]
        if case == "G":
            proposals = [[bad], [], [good]][i]
            expected = ["failed", "blocked", "passed"][i]
        if case == "H":
            reviews = folder / "reviews"
            reviews.mkdir()
            (reviews / "1.json").write_text(
                json.dumps(
                    dict(
                        schema_version=1,
                        verdict="passed",
                        summary="Scripted review control",
                        findings=[],
                    )
                )
            )
            opts = ["--review", "enforced", "--review-fixtures", reviews]
        if case == "I":
            opts = [
                "--review",
                "enforced",
                "--review-fixtures",
                root / "self-proposals/reviews",
            ]
            repo = root / "self"
            name = ["discovery", "events", "metrics"][i]
            controls = source / "benchmarks/self"
            task = controls / ("task.toml" if name == "events" else name + ".toml")
            profile = controls / (
                "verification.toml" if name == "events" else name + "-check.toml"
            )
            fixtures = root / "self-proposals" / name
            path = json.loads((fixtures / "1.json").read_text())["files"][0]["path"]
            proposals = []
        for j, proposal in enumerate(proposals, 1):
            data = proposal.replace("processor.py", path).encode()
            output = folder / f"{j}.json"
            if case == "E":
                delayed(output, data, [2, 0, 0.5, 0, 1, 0][i])
            else:
                output.write_bytes(data)
        key = cli(
            "run",
            "--queue-only",
            "--demo",
            "--repo",
            repo,
            "--task",
            task,
            "--verification",
            profile,
            "--fixtures",
            fixtures,
            "--max-retries",
            str(max(len(proposals) - 1, 0)),
            *opts,
        ).split()[1]
        tasks.append((key, expected, path, git(repo, "rev-parse", "HEAD")))
    return tasks
