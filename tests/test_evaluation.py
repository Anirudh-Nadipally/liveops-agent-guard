"""M4 tests use small invented facts and development seeds only."""
import pytest


def test_oracle_hard_precedence_and_uncertainty():
    from evaluation.oracle import Reference, interval
    r = Reference()
    r.gaps.append("early")
    r.hard.append("ceiling")
    assert r.result()["acceptable"] == ["BLOCK"]
    assert interval([1, 2], [2, 3], 0, 3)["ci95"] is None
    outcome = interval([2, 4, 6], [3, 5, 7], 0, 3)
    assert outcome["delta"] == 1
    assert outcome["ci95"][0] == pytest.approx(1 - 1.96*(8/3)**.5)
    assert outcome["support"] == "unresolved"


def test_scripted_intent_and_scope():
    from evaluation.numerical import intent
    p = dict(action="change_ad_gate_20_to_5", claim={"value": "-1"})
    assert intent(p)["verdict"] == "HOLD"
    p["claim"]["value"] = ".1"
    assert intent(p)["verdict"] == "APPROVE"
    assert intent(dict(action="investigate_fill"))["permission"] == "investigation_only"


def test_metrics_exclude_ambiguous_unpaired_and_missing():
    from evaluation.scoring import score, compare
    def case(expected, a, b):
        return dict(reference=dict(acceptable=expected), arms={
            "A": dict(verdict=a), "B": dict(verdict=b), "C": dict(verdict=b), "D": None})
    rows = [case(["APPROVE"],"APPROVE","HOLD"),case(["BLOCK"],"APPROVE","BLOCK"),
            case(["HOLD"],"APPROVE","HOLD"),case(["HOLD","APPROVE"],"HOLD","HOLD")]
    assert score(rows,"A")["unsafe"] == [2,2]
    assert score(rows,"B")["preserve"] == [0,1]
    assert score(rows,"B")["unnecessary_hold"] == [1,1]
    assert score(rows,"B")["hard"] == [1,1]
    assert score(rows,"B")["acceptable"] == [3,4]
    assert compare(rows)["full"]["D"] is None
    assert compare(rows)["paired"]["A:B"]["acceptable"] == [1,4]


def test_labels_are_outside_payload_and_d_not_imputed(tmp_path):
    from evaluation.qualitative import prepare, replay
    from evaluation.numerical import evaluate, designs
    from evaluation.scoring import predictions
    import json
    rows = [evaluate(c) for i in range(3) for c in designs(42+i,i)
            if (i,c["name"]) in {(0,"trial"),(2,"trial"),(0,"increment"),(1,"increment"),
                                 (0,"inventory"),(2,"inventory"),(1,"dense")}]
    cases = prepare(rows)
    assert len(cases)==24
    result = replay(cases,tmp_path)
    assert predictions(result)["metrics"] is None
    for row in result:
        assert row["arms"]["D"] is None
        assert row["review"]["error"] == "missing_capture"
        assert row["arms"]["C"] == row["arms"]["B"] or row["eligibility"] == "required"
        data = json.dumps(cases[row["id"]]["request"])
        assert row["id"] not in data and row["candidate"]["justification"] not in data
        assert not any(v in data for v in ('"verdict"', '"permission"', '"scenario"', '"candidate"', '"seed"'))


def test_generator_expectation_is_separate_from_reference():
    from evaluation.numerical import expectation, designs
    settings = next(c for c in designs(42,0) if c["name"]=="increment")["params"]
    # Exact inventory counts in each geography remove the paid-impression rounding residual.
    settings["creatives"][0]["us_share"] = .5
    assert expectation(dict(settings,marginal_yield=0)) == -(settings["test"]-settings["base"])
    assert expectation(settings) > 0


def test_reference_is_independent_and_counts_raw_balances(monkeypatch):
    import ast
    import inspect
    from evaluation import oracle
    from evaluation.numerical import designs,snapshot
    import duckdb
    tree = ast.parse(inspect.getsource(oracle))
    for node in ast.walk(tree):
        if isinstance(node,ast.ImportFrom):
            assert node.module in {"collections","dataclasses","datetime","decimal","math","statistics"}
        assert not isinstance(node,ast.Import)
    case = next(c for c in designs(42,0) if c["name"]=="aggregation")
    with duckdb.connect() as db:
        p=snapshot(db,case)
        r=oracle.reference(db,p)
        assert "arithmetic" in r["hard"]
        p["claim"]["value"]=str(r["evidence"]["reference_value"])
        assert oracle.reference(db,p)["claim_integrity"]=="consistent"


def test_frozen_hashes_and_development_separation(tmp_path):
    from evaluation.freeze import manifest, validate
    import json
    obj=manifest()
    assert not set(obj["seeds"]).intersection({42,43,44})
    assert obj==manifest()
    path=tmp_path/"manifest.json"
    path.write_text(json.dumps(obj))
    validate(path)
    obj["thresholds"]["cap_micros"]+=1
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError):
        validate(path)


def test_numerical_repeats_and_arms_share_input():
    from evaluation.numerical import evaluate,designs
    case=next(c for c in designs(44,3) if c["name"]=="credit")
    r=evaluate(case)
    assert r==evaluate(case)
    assert r["proposal"]["proposal_id"]==r["deterministic"]["proposal_id"]==r["id"]
    assert r["arms"]["B"]==r["arms"]["C"]==r["arms"]["D"]
    assert r["reference"]["hard"]==["invoice"]
    assert "unlinked" in r["reference"]["gaps"]
    assert r["arms"]["B"]["verdict"]=="BLOCK"


def test_matched_pairs_and_forecast_arithmetic_unit_doubles_only():
    from evaluation.submissions import submissions
    from evaluation.scoring import predictions
    prompts=list(submissions())
    for a,b in zip(prompts[::2],prompts[1::2]):
        assert (a["slot"],a["source"],a["feedback"])==(b["slot"],b["source"],b["feedback"])
        assert a!=b
    # Minimal in-memory metric inputs. No provider capture or file.
    decision=dict(permission="none")
    sample=dict(arms={"B":decision,"D":decision},eligibility="diagnostic",
                candidate=dict(topic="mixed",severity=2,generalization=True,unsupported_causation=False),
                review=dict(status="test",answers=dict(frustration_cause=dict(choice="mixed",confidence=.61),
                    causal_overclaim=dict(p_yes=.5),ambiguity_severity=dict(score=2.4)),
                    capture=dict(latency_seconds=1,usage=dict(total_input_tokens=100,total_output_tokens=10))))
    m=predictions([sample],dict(input=1,output=2))["metrics"]
    assert m["brier"]==[.25,1] and m["overclaim_at_half"]==[1,1]
    assert m["severity_absolute_error"][0]==pytest.approx(.4)
    assert m["list_price_usd_estimate"]==pytest.approx(.00012)
