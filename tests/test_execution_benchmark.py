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


def test_self_image_matches_builder():
    import tomllib

    root = Path(__file__).parents[1]
    image = (
        "software-factory-self:"
        + tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    )
    for filename in [
        "scripts/build-self-image.sh",
        "benchmarks/execution.py",
        ".factory/config.toml",
        "examples/self/metrics-check.toml",
        "examples/self/discovery-check.toml",
    ]:
        assert image in (root / filename).read_text()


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
