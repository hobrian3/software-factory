import json
from pathlib import Path

import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "benchmarks"))
    import execution

    return execution


def test_comparison_and_warmup(bench):
    def sample(mode, i, seconds, errors=None):
        return (
            "A",
            mode,
            i,
            dict(
                seconds=seconds,
                submitted=3,
                completed=3,
                passed=3,
                blocked=0,
                errors=errors or [],
            ),
        )

    rows = bench.summarize(
        [
            sample("default", 0, 100),
            sample("stable", 1, 10),
            sample("default", 1, 11),
            sample("default", 2, 13),
            sample("two", 1, 6),
            sample("four", 1, 3, ["duplicate"]),
        ]
    )
    values = {row["mode"]: row for row in rows}
    assert values["default"]["regression_pct"] == pytest.approx(20)
    assert values["two"]["speedup_default"] == 2 and values["two"]["efficiency"] == 1
    assert "speedup_default" not in values["four"]
    assert values["default"]["max_s"] == 13


def test_private_history(bench, tmp_path):
    db = bench.history(tmp_path / "history.sqlite3")
    for key, machine in [("one", 1), ("two", 2)]:
        with db:
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (key, "today", json.dumps(dict(compatibility=machine, limitations=[]))),
            )

        def crash():
            raise OSError("PRIVATE")

        bench.measure(db, key, "A", "default", 1, crash)
        bench.report(db, tmp_path / key, key)
        assert "PRIVATE" not in (tmp_path / key / "results.json").read_text()
        assert "OSError" in (tmp_path / key / "results.json").read_text()
    with pytest.raises(ValueError, match="Incompatible"):
        bench.report(db, tmp_path / "comparison", "two", "one")
    db.close()


def test_self_image_matches_builder(self_image):
    import subprocess
    import tomllib

    root = Path(__file__).parents[1]
    # Exercise the tag derivation without network or a Docker build.
    output = subprocess.check_output(
        [
            "sh",
            "-c",
            """
        release=$1
        uv() { touch "$4/software_factory-$release-py3-none-any.whl"; }
        docker() { echo "$@"; }
        FACTORY_SELF_BASE=cached
        . ./scripts/build-self-image.sh
        """,
            "scripts/build-self-image.sh",
            self_image.split(":")[1],
        ],
        cwd=root,
        text=True,
    )
    assert output.split()[3] == self_image
    config = tomllib.loads((root / ".factory/config.toml").read_text())
    assert {job["image"] for job in config["harness"]["commands"]} == {self_image}
    for name in ("metrics", "discovery"):
        profile = root / f"benchmarks/self/{name}-check.toml"
        assert tomllib.loads(profile.read_text())["image"] == self_image


@pytest.mark.parametrize(
    ("scenario", "directories"),
    [("A", {"0", "1", "linked"}), ("C", {"0"}), ("H", {"0"})],
)
def test_selective_setup(bench, tmp_path, scenario, directories):
    bench.setup(tmp_path, bench.ROOT, None, None, scenario)
    assert {p.name for p in tmp_path.iterdir()} == directories
    if scenario == "H":

        def submit(*args):
            reviews = args[args.index("--review-fixtures") + 1]
            assert json.loads((reviews / "1.json").read_text())["verdict"] == "passed"
            return "queued control"

        assert (
            bench.queue(scenario, tmp_path, bench.ROOT, tmp_path, submit)[0][0]
            == "control"
        )


@pytest.mark.parametrize(
    "override",
    [{"blocked": 0}, {"seconds": 0}, {"submitted": None}, {"errors": ["interrupted"]}],
)
def test_incomparable_outcome_counts(bench, override):
    valid = dict(seconds=8, submitted=8, completed=8, passed=7, blocked=1, errors=[])
    rows = bench.summarize(
        [
            ("A", "default", 1, valid),
            ("A", "two", 1, {**valid, "seconds": 4}),
            ("A", "two", 2, {**valid, "seconds": 4, **override}),
        ]
    )
    actual = next(row for row in rows if row["mode"] == "two")
    assert "speedup_default" not in actual and actual["comparison_gap"]


@pytest.mark.parametrize("selection", ["explicit", "xdg", "default"])
def test_compare_uses_factory_state_home(bench, monkeypatch, tmp_path, selection):
    import sys

    home = tmp_path / "user"
    xdg = tmp_path / "xdg"
    explicit = tmp_path / "explicit"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("FACTORY_HOME", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    expected = home / ".local/state/software-factory"
    if selection in {"explicit", "xdg"}:
        monkeypatch.setenv("XDG_STATE_HOME", str(xdg))
        expected = xdg / "software-factory"
    if selection == "explicit":
        monkeypatch.setenv("FACTORY_HOME", str(explicit))
        expected = explicit
    key = "a" * 32
    folder = expected / "benchmarks"
    folder.mkdir(parents=True)
    db = bench.history(folder / "history.sqlite3")
    with db:
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (key, "today", json.dumps(dict(compatibility=1, limitations=[]))),
        )
    db.close()
    monkeypatch.setattr(sys, "argv", ["execution.py", "--compare", key])
    monkeypatch.setattr(bench.os, "umask", lambda _: None)
    bench.main()
    assert (folder / key / "results.json").is_file()


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ('{"seconds":8,"errors":[],"passed":"7"}', "outcome counts"),
        ('{"seconds":8,"errors":[]}', "outcome counts"),
        ('{"seconds":NaN,"errors":[]}', "duration"),
        ('{"seconds":Infinity,"errors":[]}', "duration"),
        ('{"seconds":-Infinity,"errors":[]}', "duration"),
        (
            '{"seconds":8,"submitted":8,"completed":8,"passed":7,"blocked":0,"errors":[]}',
            "Inconsistent",
        ),
        ('{"seconds":8}', "Missing or unsuccessful"),
        ('{"seconds":', "Missing or unsuccessful"),
        ("null", "Missing or unsuccessful"),
    ],
)
def test_report_with_invalid_history(bench, tmp_path, raw, reason):
    history = bench.history(tmp_path / "history.sqlite3")
    sample = dict(seconds=8, submitted=8, completed=8, passed=7, blocked=1, errors=[])
    with history:
        for name in ("old", "new"):
            history.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (name, "today", json.dumps(dict(compatibility=1, limitations=[]))),
            )
            for mode in ("two", "default"):
                history.execute(
                    "INSERT INTO samples(session,scenario,mode,iteration,result) VALUES(?,?,?,?,?)",
                    (name, "A", mode, 1, json.dumps(sample)),
                )
        history.execute(
            "INSERT INTO samples(session,scenario,mode,iteration,result) VALUES(?,?,?,?,?)",
            ("new", "A", "two", 2, raw),
        )
    output = tmp_path / "report"
    bench.report(history, output, "new", "old")

    def reject_constant(value):
        raise AssertionError(f"Invalid JSON constant: {value}")

    report = json.loads(
        (output / "results.json").read_text(), parse_constant=reject_constant
    )
    group = next(row for row in report["summary"] if row["mode"] == "two")
    assert reason in group["comparison_gap"]
    assert not {"speedup_default", "change_pct", "blocked", "passed"} & group.keys()
    assert reason in (output / "report.md").read_text()
    assert len(report["samples"]) == 3
    assert history.execute(
        "SELECT result FROM samples WHERE iteration=2"
    ).fetchone() == (raw,)
    history.close()


def test_mixed_optional_metric_preserves_valid_comparison(bench):
    valid = dict(seconds=8, submitted=8, completed=8, passed=7, blocked=1, errors=[])
    (row,) = bench.summarize(
        [
            ("A", "default", 1, {**valid, "latency_s": 3}),
            ("A", "default", 2, {**valid, "latency_s": "unknown"}),
        ]
    )
    assert "latency_s" not in row
    assert row["speedup_default"] == 1


def test_history_cannot_supply_derived_metrics(bench):
    sample = dict(
        seconds=8,
        submitted=8,
        completed=8,
        passed=7,
        blocked=9,
        errors=[],
        speedup_default=123,
        outcomes=4,
        comparison_gap=9,
    )
    (row,) = bench.summarize([("A", "two", 1, sample)])
    assert row["outcomes"] is None
    assert row["comparison_gap"] == "Incomplete or invalid outcomes"
    assert "speedup_default" not in row


def test_worker_blocked_rates_and_integer_counts_compare(bench):
    sample = dict(seconds=8, submitted=8, completed=8, passed=7, errors=[])
    rows = bench.summarize(
        [
            ("G", "default", 1, {**sample, "blocked": 0.125}),
            ("G", "two", 1, {**sample, "blocked": 1, "seconds": 4}),
        ]
    )
    row = next(row for row in rows if row["mode"] == "two")
    assert row["speedup_default"] == 2
    assert row["blocked"] == 0.125
