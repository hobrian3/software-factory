import hashlib
import json
import tomllib
from types import SimpleNamespace

import pytest
from test_maintenance import commit, configure

from software_factory import observations, updates, workspace
from software_factory.agents.reviewer import CodexReviewer, guidance
from software_factory.evaluation import summarize
from software_factory.maintenance import rubric, rules


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def calibration(identity):
    return dict(
        identity=identity,
        execution_type="live",
        quality="met",
        qualification="met",
        metrics=dict(
            reviews=8,
            claims_sha256="a" * 64,
            repeated_candidates=4,
            consistency=1.0,
            abstentions=0,
            execution_failures=0,
            candidate=dict(
                tp=4,
                tn=4,
                fp=0,
                fn=0,
                precision=1.0,
                recall=1.0,
                false_positive_rate=0.0,
            ),
            finding=dict(
                tp=4, fp=0, fn=0, precision=1.0, recall=1.0, severity_accuracy=1.0
            ),
        ),
    )


@pytest.fixture
def release(repo, factory, tmp_path, monkeypatch):
    configure(repo)
    policy = repo / rules.CONFIG
    grant = tmp_path / "grant.toml"
    corpus = tmp_path / "private-corpus.json"
    report = tmp_path / "private-calibration.json"
    label = dict(
        file="app.py",
        line=1,
        rule="boundaries",
        severity="high",
        mechanism="print",
        consequence="stdout",
    )
    corpus.write_text(
        json.dumps(
            [dict(files={"app.py": f"print({i})"}, expected=label) for i in range(2)]
            + [dict(files={"app.py": f"x = {i}"}, expected=None) for i in range(2)]
        )
    )
    corpus.chmod(0o600)
    calls = []
    response = dict(schema_version=1, verdict="passed", summary="Reviewed", findings=[])

    def provider(self, request, timeout):
        calls.append(request)
        return json.dumps(response).encode()

    monkeypatch.setattr(CodexReviewer, "review", provider)
    monkeypatch.setattr(updates, "offline", lambda: False)

    def invoke(code=0):
        return json.loads(
            factory(
                "maintenance",
                "release",
                "v2.0.0",
                "--repo",
                repo,
                "--revision",
                "HEAD",
                "--json",
                "--review-policy",
                grant,
                code=code,
            )
        )

    def prepare(risk="normal", *, diagrams=False):
        if diagrams:
            cases = json.loads(corpus.read_bytes())
            cases[1]["expected"]["rule"] = "diagrams"
            corpus.write_text(json.dumps(cases))
        with policy.open("a") as stream:
            stream.write(
                "\n[rubric.boundaries]\ndomain='architecture'\n"
                f"requirement='Keep stdout writes outside run'\nrisk='{risk}'\n"
            )
            if diagrams:
                stream.write(
                    "\n[rubric.diagrams]\ndomain='architecture'\n"
                    "requirement='Document stdout flows'\nrisk='normal'\n"
                )
        (repo / "processor.py").write_text("def run(limit=1):\n    print(0)\n")
        (repo / "README.md").write_text("excluded repository content")
        commit(repo)
        fields = dict(
            repository=observations.repository_id(repo),
            paths=["processor.py"],
            triggers=["release"],
            agent="codex",
            model="mock-model",
            budget=1,
            timeout=20,
            policy_sha256=sha(policy),
            corpus=str(corpus),
            corpus_sha256=sha(corpus),
            calibration=str(report),
            calibration_sha256="0" * 64,
            adjudicated_sha256="a" * 64,
        )

        def authorize():
            grant.write_text(
                "".join(f"{k}={json.dumps(v)}\n" for k, v in fields.items())
            )
            grant.chmod(0o600)

        authorize()
        permission = rubric.Permission.model_validate(tomllib.loads(grant.read_text()))
        config, _ = rules.policy(repo, "HEAD")
        data = calibration(rubric.identity(config, permission))
        claims = tmp_path / "claims.json"
        rows = []
        for iteration in (1, 2):
            for number, case in enumerate(json.loads(corpus.read_bytes()), 1):
                label = case["expected"]
                items = []
                if label:
                    items.append(
                        dict(
                            file="app.py",
                            line=1,
                            rule=label["rule"],
                            severity="high",
                            category="architecture",
                            evidence=case["files"]["app.py"],
                            observed="Direct print",
                            impact="Unexpected stdout",
                            expected="No direct print",
                        )
                    )
                rows.append(
                    dict(
                        identity=data["identity"],
                        iteration=iteration,
                        case=number,
                        verdict="changes_requested" if items else "passed",
                        findings=items,
                    )
                )
        claims.write_text(json.dumps(rows))
        claims.chmod(0o600)
        fields["adjudicated_sha256"] = data["metrics"]["claims_sha256"] = sha(claims)

        def save():
            report.write_text(json.dumps(data))
            report.chmod(0o600)
            fields["calibration_sha256"] = sha(report)
            authorize()

        save()
        return SimpleNamespace(
            calls=calls,
            invoke=invoke,
            response=response,
            grant=grant,
            policy=policy,
            fields=fields,
            authorize=authorize,
            corpus=corpus,
            report=report,
            claims=claims,
            data=data,
            save=save,
        )

    return prepare


@pytest.mark.parametrize(
    ("risk", "status"), [("normal", "passed"), ("high", "unverified")]
)
def test_qualified_receipt_and_scope(release, risk, status):
    case = release(risk)
    first = case.invoke()
    second = case.invoke()
    assert first["review_status"] == second["review_status"] == status
    assert ("human_review_required" in first["reason"]) == (risk == "high")
    assert first["review"]["verdict"] == "passed"
    assert first["review"] == second["review"]
    (request,) = case.calls
    assert list(request.candidate) == ["processor.py"]
    prompt = guidance(request) + request.model_dump_json()
    assert "Keep stdout writes outside run" in prompt
    assert "excluded repository content" not in prompt
    assert '"corpus"' not in prompt and '"calibration"' not in prompt
    for private in (
        str(case.report.parent),
        "repeated_candidates",
        "private-corpus.json",
    ):
        assert private not in prompt and private not in json.dumps(first)
    case.grant.unlink()
    revoked = case.invoke()
    assert revoked["review_status"] == "unverified" and "review" not in revoked
    assert len(case.calls) == 1


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "stale_report",
        "stale_corpus",
        "missing_model",
        "changed_model",
        "missing_adjudication",
        "changed_adjudication",
        "changed_policy",
    ],
)
def test_unqualified_never_calls_reviewer(calibration_case, repo, fault):
    case = calibration_case
    if fault == "missing":
        case.report.unlink()
    elif fault == "stale_report":
        case.report.write_text(case.report.read_text() + "\n")
    elif fault == "stale_corpus":
        case.corpus.write_text("[]\n")
    elif fault == "missing_adjudication":
        del case.fields["adjudicated_sha256"]
        case.authorize()
    elif fault == "changed_adjudication":
        case.fields["adjudicated_sha256"] = "b" * 64
        case.authorize()
    elif fault == "missing_model":
        del case.fields["model"]
        case.authorize()
    elif fault == "changed_model":
        case.fields["model"] = "other-model"
        case.authorize()
    elif fault == "changed_policy":
        with case.policy.open("a") as stream:
            stream.write("# changed raw bytes\n")
        commit(repo)
    result = case.invoke()
    assert result["status"] == "reported" and result["review_status"] == "unverified"
    assert not case.calls and "review" not in result


@pytest.fixture
def calibration_case(release, monkeypatch):
    # These matrices vary policy, calibration or reviewer evidence, not the
    # analyzer boundary. Evaluate the synthetic repository anew for each case.
    case = release()
    monkeypatch.setattr(rules, "compare", rules.evaluate)
    return case


def test_calibration_fixture_matches_isolated_analysis(release, repo):
    case = release()
    for changed in (False, True):
        if changed:
            with case.policy.open("a") as stream:
                stream.write("# changed raw bytes\n")
            commit(repo)
        head = workspace.revision(repo, "HEAD")
        args = (
            repo,
            observations.repository_id(repo),
            None,
            head,
            *rules.policy(repo, head),
        )
        assert rules.compare(*args) == json.loads(json.dumps(rules.evaluate(*args)))


@pytest.mark.parametrize(
    "change",
    [
        {"execution_type": "scripted"},
        {"identity": "f" * 64},
        {"qualification": "unverified"},
        {"quality": "below_threshold"},
        {"metrics": {"claims_sha256": "b" * 64}},
        {"metrics": {"consistency": 0.5}},
        {"metrics": {"consistency": 0.95}},
        {"metrics": {"consistency": float("inf")}},
        {"metrics": {"repeated_candidates": -1}},
        {"metrics": {"repeated_candidates": 3}},
        {"metrics": {"reviews": 7}},
        {"metrics": {"reviews": 4}},
        {"metrics": {"reviews": 44}},
        {"metrics": {"abstentions": False}},
        {"metrics": {"abstentions": 1}},
        {"metrics": {"execution_failures": 1}},
    ],
)
def test_pinned_but_invalid_calibration(calibration_case, change):
    case = calibration_case
    if "metrics" in change:
        case.data["metrics"].update(change["metrics"])
    else:
        case.data.update(change)
    case.save()
    result = case.invoke()
    assert result["review_status"] == "unverified" and not case.calls


@pytest.mark.parametrize(
    ("group", "change"),
    [
        ("candidate", {"tp": 3, "tn": 5}),  # Same total, wrong control count.
        ("candidate", {"tn": 0}),
        ("candidate", {"fp": False}),
        ("candidate", {"precision": float("nan")}),
        ("candidate", {"recall": 0.95}),
        ("candidate", {"false_positive_rate": 0.01}),
        ("finding", {"tp": 0}),
        ("finding", {"fp": -1}),
        ("finding", {"fp": 1}),
        ("finding", {"fn": 1}),
        ("finding", {"severity_accuracy": 0.99}),
        ("finding", {"recall": True}),
    ],
)
def test_inconsistent_receipt_never_authorizes_review(calibration_case, group, change):
    case = calibration_case
    case.data["metrics"][group].update(change)
    case.save()
    result = case.invoke()
    assert result["review_status"] == "unverified" and not case.calls


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "stale",
        "permissions",
        "symlink",
        "duplicate",
        "order",
        "identity",
        "duplicate_key",
        "invalid_case",
        "severity",
        "mechanism",
        "consequence",
        "citation",
        "category",
        "abstention",
        "extra_finding",
        "contradiction",
        "oversized",
        "truncated",
    ],
)
def test_scores_require_actual_adjudicated_claims(calibration_case, fault):
    case = calibration_case
    path = case.claims
    rows = json.loads(path.read_bytes())
    item = rows[0]["findings"][0]
    if fault == "missing":
        path.unlink()
    elif fault == "stale":
        path.write_bytes(path.read_bytes() + b"\n")
    elif fault == "permissions":
        path.chmod(0o644)
    elif fault == "symlink":
        path.symlink_to(path.rename(path.with_suffix(".backup")))
    else:
        if fault == "duplicate":
            rows[-1] = rows[0]
        elif fault == "order":
            rows.reverse()
        elif fault == "identity":
            rows[0]["identity"] = "e" * 64
        elif fault == "invalid_case":
            rows[0]["case"] = True
        elif fault == "abstention":
            rows[2]["verdict"] = "insufficient_evidence"
        elif fault == "extra_finding":
            rows[0]["findings"].append(item)
        elif fault == "contradiction":
            rows[0]["verdict"] = "passed"
        elif fault == "truncated":
            rows.pop()
        elif fault not in ("duplicate_key", "oversized"):
            item.update(
                {
                    "severity": {"severity": "low"},
                    "mechanism": {"observed": "unrelated"},
                    "consequence": {"impact": "unrelated"},
                    "citation": {"evidence": "print(99)"},
                    "category": {"category": "requirements"},
                }[fault]
            )
        text = json.dumps(rows)
        if fault == "duplicate_key":
            text = text.replace('"case": 1', '"case": 2, "case": 1', 1)
        if fault == "oversized":
            text += " " * (8 * 1024 * 1024)
        path.write_text(text)
        # Even re-pinning both files cannot make incompatible claims score perfectly.
        case.fields["adjudicated_sha256"] = case.data["metrics"]["claims_sha256"] = sha(
            path
        )
        case.save()
    result = case.invoke()
    assert result["review_status"] == "unverified" and not case.calls
    assert "Unexpected stdout" not in json.dumps(result)


def finding():
    return dict(
        rule="boundaries",
        file="processor.py",
        line=2,
        severity="critical",
        category="architecture",
        expected="No direct print",
        observed="Direct print",
        evidence="print(0)",
        impact="Unexpected stdout",
        description="Writes to stdout",
        recommendation="Return the value",
        suggested_test="Check captured stdout",
    )


def test_same_source_line_keeps_both_criteria(release, factory, repo):
    case = release(diagrams=True)
    case.response.update(
        verdict="changes_requested",
        findings=[finding(), dict(finding(), rule="diagrams")],
    )
    scan = case.invoke()
    history = json.loads(factory("maintenance", "cleanup", "list", "--repo", repo))
    for items in (scan["findings"], history["observations"]):
        assert sorted(f["criterion"] for f in items if f["rule"] == "REVIEW") == [
            "boundaries",
            "diagrams",
        ]


def test_exact_evidence_is_advisory(release):
    case = release()
    case.response.update(verdict="changes_requested", findings=[finding()])
    result = case.invoke()
    assert (
        result["status"] == "reported"
        and result["review_status"] == "changes_requested"
    )
    (item,) = [item for item in result["findings"] if item["source"] == "reviewer"]
    assert item["severity"] == "advisory" and item["reviewer_severity"] == "critical"
    assert item["criterion"] == "boundaries" and item["evidence"] == "print(0)"
    assert item["expected"] == "No direct print" and item["observed"] == "Direct print"


@pytest.mark.parametrize(
    "change",
    [
        {"rule": None},
        {"rule": "other"},
        {"category": "requirements"},
        {"expected": None},
        {"observed": None},
        {"impact": None},
        {"evidence": "print"},
        {"evidence": "print(1)"},
        {"line": 1},
        {"line": 3},
        {"file": "README.md", "line": 1, "evidence": "excluded repository content"},
    ],
)
def test_unsupported_claim_has_no_authority(calibration_case, change):
    case = calibration_case
    item = finding() | change
    case.response.update(
        verdict="changes_requested",
        findings=[{k: v for k, v in item.items() if v is not None}],
    )
    result = case.invoke()
    assert len(case.calls) == 1
    assert result["status"] == "reported" and result["review_status"] == "unverified"
    assert not result["findings"]


def test_identical_repeats_cannot_have_one_extra_finding():
    cases = [SimpleNamespace(expected=True if i < 5 else None) for i in range(10)]
    metrics = calibration("unused")["metrics"]
    metrics.update(reviews=20, repeated_candidates=10)
    metrics["candidate"].update(tp=10, tn=10)
    metrics["finding"].update(tp=10, fp=1, precision=10 / 11)
    assert not rubric._complete_metrics(metrics, cases)
    metrics["consistency"] = 0.9
    assert rubric._complete_metrics(metrics, cases)


def test_mixed_defect_and_control_need_two_inconsistent_cases():
    cases = [SimpleNamespace(expected=True if i < 2 else None) for i in range(4)]
    metrics = calibration("unused")["metrics"]
    metrics["candidate"].update(
        tp=3, tn=3, fp=1, fn=1, precision=0.75, recall=0.75, false_positive_rate=0.25
    )
    metrics["finding"].update(tp=3, fp=1, fn=1, precision=0.75, recall=0.75)
    metrics["consistency"] = 0.75
    assert not rubric._complete_metrics(metrics, cases)
    metrics["consistency"] = 0.5
    assert rubric._complete_metrics(metrics, cases)
    metrics["consistency"] = 0.25
    assert not rubric._complete_metrics(metrics, cases)


def test_severity_and_control_mismatch_require_separate_cases():
    cases = [SimpleNamespace(expected=True if i < 5 else None) for i in range(10)]
    metrics = calibration("unused")["metrics"]
    metrics.update(reviews=40, repeated_candidates=10, consistency=0.9)
    metrics["candidate"].update(
        tp=20, tn=19, fp=1, precision=20 / 21, false_positive_rate=0.05
    )
    metrics["finding"].update(tp=20, fp=1, precision=20 / 21, severity_accuracy=0.95)
    assert not rubric._complete_metrics(metrics, cases)
    metrics["consistency"] = 0.8
    assert rubric._complete_metrics(metrics, cases)


def test_consistency_uses_sorted_findings_not_first_match_severity():
    cases = [SimpleNamespace(expected=True if i < 2 else None) for i in range(4)]
    rows = []
    for i, case in enumerate(cases):
        for iteration in range(2):
            items = [] if case.expected is None else [finding()]
            if i == 0:
                items.append(finding() | {"severity": "low"})
                if iteration:
                    items.reverse()
            rows.append(
                dict(
                    outcome="tp" if items else "tn",
                    severity_correct=bool(items and items[0]["severity"] == "critical"),
                    review=dict(
                        patch_sha256=str(i),
                        verdict="changes_requested" if items else "passed",
                        findings=items,
                        duration_seconds=0,
                        usage=None,
                    ),
                )
            )
    metrics = summarize(rows)
    assert metrics["consistency"] == 1
    assert metrics["finding"]["severity_accuracy"] == 0.75
    assert rubric._complete_metrics(metrics, cases)
    metrics["finding"].update(fp=0, precision=1.0)
    assert not rubric._complete_metrics(metrics, cases)


@pytest.mark.parametrize("changed_trigger", ["release", "scheduled"])
def test_dispatch_prompt_invalidates_calibration(release, monkeypatch, changed_trigger):
    case = release()
    original = rubric.request

    def changed(context, head, criteria, trigger):
        request = original(context, head, criteria, trigger)
        if trigger == changed_trigger:
            request.verification["extra"] = True
        return request

    monkeypatch.setattr(rubric, "request", changed)
    assert case.invoke()["review_status"] == "unverified"
    assert not case.calls


def test_calibration_revoked_before_dispatch(release, monkeypatch):
    case = release()
    original = rubric.request

    def withdraw(context, head, criteria, trigger):
        if trigger == "release" and "processor.py" in context:
            case.report.unlink()
        return original(context, head, criteria, trigger)

    monkeypatch.setattr(rubric, "request", withdraw)
    assert case.invoke()["review_status"] == "unverified"
    assert not case.report.exists()
    assert not case.calls


def test_effective_prompt_invalidates_calibration(release, monkeypatch):
    case = release()
    monkeypatch.setattr(rubric.reviewer, "guidance", lambda request: "different")
    assert case.invoke()["review_status"] == "unverified"
    assert not case.calls


def test_revoked_during_review_discards_response(release, monkeypatch):
    case = release()

    def revoke(self, request, timeout):
        case.calls.append(request)
        case.grant.unlink()
        return json.dumps(case.response).encode()

    monkeypatch.setattr(CodexReviewer, "review", revoke)
    result = case.invoke()
    assert len(case.calls) == 1
    assert result["review_status"] == "unverified" and "review" not in result


def test_pass_cannot_clear_static_failure(release, repo):
    case = release()
    (repo / "Guide.md").write_text("`demo run`\n| `demo run --limit` | `2` |\n")
    commit(repo)
    result = case.invoke(code=1)
    assert len(case.calls) == 1 and result["status"] == "failed"
    assert "DOC_DEFAULT" in {item["rule"] for item in result["findings"]}
