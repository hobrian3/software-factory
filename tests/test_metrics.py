import io
import json
from contextlib import closing

from software_factory.agents import codex_usage
from software_factory.artifacts import Run, connect
from software_factory.metrics import summarize


def test_empty_and_partial_usage(factory):
    empty = json.loads(factory("metrics"))
    assert empty["success_rate"] is None and empty["blocked_rate"] is None
    assert empty["duration_seconds"] is None and empty["usage"]["input_tokens"] is None
    events = io.BytesIO(
        b'not json\n{"type":"turn.completed","usage":{"input_tokens":2,"output_tokens":3}}\n{"type":"turn.completed","usage":{"input_tokens":5,"cached_input_tokens":4}}\n'
    )
    usage = codex_usage(events)
    assert usage == {"input_tokens": 7, "output_tokens": 3, "cached_input_tokens": 4}
    result = summarize(
        [dict(status="passed", agent_calls=[{"usage": usage}, {"usage": None}])]
    )
    assert result["usage_samples"]["input_tokens"] == 1
    assert result["usage"]["cost_usd"] is None and result["agent_calls"] == 2


def test_rates_after_resume(factory, tmp_path):
    out = tmp_path / "state"
    with closing(connect(out)) as db:
        run = Run(out, db)
        run.finish("blocked", error="private")
        run.report["attempts"] = [dict(status="failed"), dict(status="passed")]
        run.finish("passed", execution_seconds=3.5)
        Run(out, db).transition("queued")
        Run(out, db).finish("failed", baseline=dict(status="passed"))
    result = json.loads(factory("metrics"))
    assert result["total_runs"] == 3 and result["total_executions"] == 2
    assert (
        result["success_rate"]
        == result["failure_rate"]
        == result["blocked_rate"]
        == 0.5
    )
    assert result["first_attempt_success_rate"] == 0
    assert result["repair_attempts"] == 1 and result["timed_runs"] == 1
    assert result["failure_categories"] == {
        "blocked": 1,
        "failed": 1,
        "baseline_passed": 1,
    }
    assert "private" not in json.dumps(result)
