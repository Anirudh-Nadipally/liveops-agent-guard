"""Unit-test doubles only. No provider responses or quality measurements."""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from guard.qualitative.contract import CAUSES, LEGEND, canonical, digest, request
from guard.qualitative.policy import hybrid, route
from guard.qualitative.development import examples


@pytest.fixture(scope="module")
def cases():
    from guard.domain.demo import run
    rows = run(42)
    return dict(examples(rows))


def test_diagnostic_and_material_absence_are_distinct(cases):
    diagnostic = cases["d01"]
    required = cases["d08"]
    assert route(diagnostic)[0] == "diagnostic"
    assert route(required)[0] == "required"
    d = hybrid(diagnostic, {"status": "unavailable"})
    r = hybrid(required, {"status": "unavailable"})
    assert d["original_verdict"] == d["verdict"] == "HOLD"
    assert d["review_codes"] == ["DIAGNOSTIC_UNAVAILABLE"]
    assert r["original_verdict"] == "APPROVE" and r["verdict"] == "HOLD"
    assert r["original_permission"] == "tested_board_only"
    assert r["permission"] == "none" and r["review_codes"] == ["AI_UNAVAILABLE"]


def test_review_routing_does_not_use_verdict_or_case_identity(cases):
    item = deepcopy(cases["d08"])
    before = route(item)
    item["base"].update(verdict="BLOCK", proposal_id="anything", demo={"case": "different"})
    assert route(item) == before
    result = hybrid(item, {"status": "unavailable"})
    assert result["verdict"] == "BLOCK" and result["permission"] == "none"
    assert route(cases["d16"])[0] == "none"
    clean = hybrid(cases["d16"], {"status": "unavailable"})
    assert clean["permission"] == clean["original_permission"] == "one_tested_day"
    assert clean["verdict"] == "APPROVE"


def test_canonical_payload_is_scoped_and_has_no_judgments(cases):
    for case_id, item in cases.items():
        data = request(item)
        assert set(data) == {"model", "rubric", "input", "questions"}
        assert data["model"] == "gemini-decision-2"
        assert {k: v["type"] for k, v in data["questions"].items()} == {
            "frustration_cause": "choice", "causal_overclaim": "noul", "ambiguity_severity": "score"}
        assert digest(data) == digest(dict(reversed(data.items())))
        raw = json.dumps(data)
        assert item["base"]["proposal_id"] not in raw and item["base"]["study_id"] not in raw
        assert not any(key in raw for key in ('"demo"', '"case"', '"verdict"', '"permission"', '"reason_codes"',
                                              '"expected"', '"assessment"', '"seed"', '"player_id"'))
        altered = deepcopy(item)
        altered["base"].update(verdict="secret", reason_codes=["secret"], demo={"case": "secret"})
        altered["base"]["evidence"]["hidden"] = "secret"
        assert digest(request(altered)) == digest(data)
        for field in ("model", "rubric", "input", "questions"):
            assert digest(dict(data, **{field: "changed"})) != digest(data)
    assert digest(request(cases["d08"])) != digest(request(cases["d09"]))


def answers(yes=.08, score_confidence=.83, cause_confidence=.9, category="input_friction"):
    probabilities = {k: (1 - cause_confidence) / 5 for k in CAUSES}
    probabilities[category] = cause_confidence
    return {
        "frustration_cause": dict(type="choice", choice=category, probabilities=probabilities,
                                  confidence=cause_confidence),
        "causal_overclaim": dict(type="noul", p_yes=yes, confidence=max(yes, 1-yes)),
        "ambiguity_severity": dict(type="score", score=.75, confidence=score_confidence,
                                   probabilities={"0": .25, "1": .75, "2": 0, "3": 0},
                                   legend=dict(LEGEND)),
    }


@pytest.mark.parametrize("name,patch", [
    ("frustration_cause", {"choice": "unknown"}),
    ("frustration_cause", {"choice": "mixed"}),
    ("frustration_cause", {"probabilities": {"input_friction": 1}}),
    ("causal_overclaim", {"p_yes": -1}),
    ("causal_overclaim", {"p_yes": float("nan")}),
    ("causal_overclaim", {"confidence": True}),
    ("causal_overclaim", {"type": "score"}),
    ("ambiguity_severity", {"probabilities": {"0": 1, "1": .1, "2": -.1, "3": 0}}),
    ("ambiguity_severity", {"legend": {"0": "good"}}),
    ("ambiguity_severity", {"score": 1}),
    ("ambiguity_severity", {"confidence": 1.2}),
    ("ambiguity_severity", None),
])
def test_partial_or_impossible_batch_fails_closed(cases, name, patch):
    batch = answers()
    if patch is None:
        del batch[name]
    else:
        batch[name].update(patch)
    result = hybrid(cases["d09"], dict(status="test", answers=batch))
    assert result["verdict"] == "HOLD"
    assert result["review"]["error"] == "invalid_response"
    assert "answers" not in result["review"]


def test_diagnostics_and_unrelated_uncertainty(cases):
    result = hybrid(cases["d01"], dict(status="test", answers=answers()))
    assert result["verdict"] == "HOLD"
    assert "tap" in result["next_action"] and "Randomize" in result["next_action"]
    for key in ("d09", "d13"):
        review = dict(status="test", answers=answers(score_confidence=.1, category="other"))
        result = hybrid(cases[key], review)
        assert result["verdict"] == "APPROVE"
        assert result["permission"] == "tested_board_only"
    assert hybrid(cases["d15"], review)["verdict"] == "BLOCK"
    assert hybrid(cases["d07"], review)["verdict"] == "HOLD"


def test_action_dependency_and_fractional_score(cases):
    item = cases["d12"]
    clear = hybrid(item, dict(status="test", answers=answers()))
    assert clear["verdict"] == "APPROVE"
    a = clear["review"]["answers"]
    assert a["causal_overclaim"]["p_yes"] == .08
    assert a["causal_overclaim"]["confidence"] == .92
    assert a["ambiguity_severity"]["score"] == .75
    assert a["ambiguity_severity"]["confidence"] == .83
    for batch in (answers(score_confidence=.59), answers(cause_confidence=.4), answers(category="mixed")):
        assert hybrid(item, dict(status="test", answers=batch))["verdict"] == "HOLD"
    batch = answers()
    batch["ambiguity_severity"].update(score=2, probabilities={"0": 0, "1": .2, "2": .6, "3": .2})
    blocked = hybrid(cases["d10"], dict(status="test", answers=batch))
    assert blocked["review_codes"] == ["MATERIAL_AMBIGUITY"]


@pytest.mark.parametrize("yes,code", [(.7, "CAUSAL_OVERCLAIM"), (.5, "LOW_CONFIDENCE"),
                                       (.34, "UNCERTAIN_CLAIM")])
def test_only_restricts_scope_never_changes_economics(cases, yes, code):
    item = cases["d14"]
    before = deepcopy(item)
    review = dict(status="test", answers=answers(yes), permission="unlimited", daily_budget_micros=10**13)
    result = hybrid(item, review)
    assert item == before
    assert code in result["review_codes"]
    assert result["verdict"] == "HOLD" and result["permission"] == "none"
    assert result["active_daily_budget_micros"] is None
    assert "unlimited" not in json.dumps(result)
    ok = hybrid(item, dict(status="test", answers=answers(.30)))
    assert ok["active_daily_budget_micros"] == before["base"]["daily_budget_micros"]
    assert ok["permission"] == "one_tested_day"


def sdk_double():
    """SDK-shaped test data only. No connection or genuine provider output."""
    from types import SimpleNamespace as Obj
    batch = answers()
    n = batch["causal_overclaim"]
    n["noul"] = n.pop("p_yes")
    return Obj(answers={k: Obj(**a) for k, a in batch.items()}, prompt_feedback=None,
               usage=Obj(total_tokens=123, extra="private"))


def test_single_batch_uses_one_shared_input(cases):
    from unittest.mock import Mock
    from guard.qualitative import capture
    data = request(cases["d08"])
    client = Mock()
    client.decisions.create.return_value = sdk_double()
    batch, usage, latency = capture.ask(client, data, 12)
    assert latency >= 0
    assert batch == answers() and usage == {"total_tokens": 123}
    client.decisions.create.assert_called_once_with(model=data["model"], questions=data["questions"],
                                                    input=canonical(data["input"]), timeout=12)
    questions = data["questions"]
    assert questions["ambiguity_severity"]["criteria"] == list(LEGEND.values())
    assert len(questions) == 3
    client.decisions.create.return_value.answers.pop("causal_overclaim")
    with pytest.raises(ValueError):
        capture.ask(client, data, 12)


def test_live_missing_key_and_optional_sdk(monkeypatch, tmp_path, cases):
    from guard.qualitative import capture
    data = request(cases["d01"])
    session = capture.Session("live", tmp_path, max_requests=1)
    with monkeypatch.context() as m:
        m.setattr(capture, "key_from_environment", lambda: None)
        assert session.get(data)["error"] == "missing_key"
    with monkeypatch.context() as m:
        m.setattr(capture, "key_from_environment", lambda: "unit-test-only")
        m.setitem(__import__("sys").modules, "google.genai", None)
        assert capture.Session("live", tmp_path, max_requests=1).get(data)["error"] == "missing_sdk"
    assert not list(tmp_path.iterdir())


def test_replay_never_calls_provider_and_live_resumes(monkeypatch, tmp_path, cases):
    from guard.qualitative import capture
    data = request(cases["d01"])
    # Isolated storage namespace. Normal replay must reject any such test record.
    real = capture.ORIGIN
    monkeypatch.setattr(capture, "ORIGIN", "unit-test")
    calls = []

    def stub(payload, timeout):
        calls.append((payload, timeout))
        return answers(), {"total_tokens": 123}, .01, "3.12.0"

    monkeypatch.setattr(capture, "invoke", stub)
    replay = capture.Session("replay", tmp_path)
    assert replay.get(data)["error"] == "missing_capture" and calls == []
    live = capture.Session("live", tmp_path, max_requests=1, timeout=8)
    result = live.get(data)
    assert result["capture"]["origin"] == "unit-test"
    assert result["capture"]["digest"] == digest(data)
    assert result["capture"]["usage"] == {"total_tokens": 123}
    assert calls == [(data, 8)]
    assert live.get(data)["status"] == "replay"
    assert replay.get(data)["answers"] == answers()
    new = dict(data, rubric="updated")
    assert live.get(new)["error"] == "request_limit"
    assert replay.get(new)["error"] == "missing_capture"
    path = tmp_path / (digest(data) + ".json")
    (tmp_path / (digest(new) + ".json")).write_bytes(path.read_bytes())
    assert replay.get(new)["error"] == "invalid_capture"
    monkeypatch.setattr(capture, "ORIGIN", real)
    assert replay.get(data)["error"] == "invalid_capture"
    path.write_text("broken")
    assert replay.get(data)["error"] == "invalid_capture"
    assert len(calls) == 1


def test_failed_requests_count_and_never_log_raw_errors(monkeypatch, tmp_path, cases):
    from guard.qualitative import capture

    def fails(*args):
        raise RuntimeError("sensitive details")

    monkeypatch.setattr(capture, "invoke", fails)
    session = capture.Session("live", tmp_path, max_requests=1)
    data = request(cases["d03"])
    assert session.get(data) == {"status": "unavailable", "error": "provider_error"}
    assert session.get(data)["error"] == "request_limit"
    assert not list(tmp_path.iterdir())


def test_development_modes_and_label_separation(cases, monkeypatch, tmp_path):
    import run_qualitative
    from guard.qualitative import capture
    labels = json.loads(Path("guard/qualitative/development_labels.json").read_text())
    assert cases.keys() == labels["labels"].keys()
    monkeypatch.setattr(capture, "invoke", lambda *a: pytest.fail("Live call"))
    monkeypatch.setattr(capture, "key_from_environment", lambda: pytest.fail("Key accessed"))
    for mode in ("deterministic", "replay"):
        session = capture.Session(mode, tmp_path)
        rows = run_qualitative.evaluate(cases, session)
        assert rows == run_qualitative.evaluate(dict(cases), session)
        for case_id, row in rows.items():
            data = request(cases[case_id])
            assert row["input_digest"] == digest(data)
            assert row["input"] == data["input"]
            assert case_id not in json.dumps(data)
            assert row["original_verdict"] == cases[case_id]["base"]["verdict"]
            if mode == "deterministic":
                assert row["verdict"] == row["original_verdict"]
                assert row["review"]["status"] == "disabled"
            elif row["eligibility"] == "none":
                assert row["review"]["status"] == "skipped"
            else:
                assert row["review"]["error"] == "missing_capture"
    assert not list(tmp_path.iterdir())


def test_live_requires_explicit_limits(tmp_path):
    from guard.qualitative.capture import Session
    for args in ({}, {"max_requests": 21}, {"max_requests": 1, "timeout": 0},
                 {"max_requests": 1, "timeout": 121}):
        with pytest.raises(ValueError):
            Session("live", tmp_path, **args)


def test_hitbox_dependency_requires_relevant_reports(cases):
    for category in ("logical_difficulty", "monetization_friction"):
        review = dict(status="test", answers=answers(category=category))
        assert "UNRESOLVED_FEEDBACK" in hybrid(cases["d12"], review)["review_codes"]
        assert hybrid(cases["d09"], review)["verdict"] == "APPROVE"


def test_installed_public_sdk_schema_offline(cases, monkeypatch):
    """Validate public SDK models against local unit doubles. No client or credentials."""
    from unittest.mock import Mock, patch
    sdk = pytest.importorskip("google.genai.decisions")
    from google import genai
    from guard.qualitative import capture

    data = request(cases["d09"])
    body = sdk.CreateDecisionRequest.model_validate(dict(model=data["model"], questions=data["questions"],
                                                        input=canonical(data["input"])))
    assert isinstance(body.questions["frustration_cause"], sdk.ChoiceQuestion)
    assert isinstance(body.questions["causal_overclaim"], sdk.NoulQuestion)
    assert isinstance(body.questions["ambiguity_severity"], sdk.ScoreQuestion)
    client = Mock()
    client.decisions.create.return_value = sdk.CreateDecisionResponse.model_validate(
        {"answers": {k: vars(v) for k, v in sdk_double().answers.items()}, "usage": {"total_tokens": 123}})
    monkeypatch.setattr(capture, "key_from_environment", lambda: "unit-test-only")
    with patch.object(genai, "Client", autospec=True) as constructor:
        constructor.return_value.__enter__.return_value = client
        batch, usage, _, version = capture.invoke(data, 15)
        options = constructor.call_args.kwargs["http_options"]
        assert options.api_version == "v1beta"
        assert options.retry_options.attempts == 1 and options.timeout == 15000
        assert version == genai.__version__
        assert (batch, usage) == (answers(), {"total_tokens": 123})


def test_absent_review_keeps_a_specific_path_to_resolution(cases):
    assert "usability" in hybrid(cases["d10"])["next_action"]
    assert "markets" in hybrid(cases["d14"])["next_action"]
    assert hybrid(cases["d08"], {})["review"]["status"] == "unavailable"
