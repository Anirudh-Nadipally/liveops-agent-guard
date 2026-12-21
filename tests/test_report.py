"""Presentation checks against the frozen artifacts. Never write to the replay store."""
import json
from pathlib import Path

import pytest


def read(name):
    return json.loads(Path("outputs", name + ".json").read_bytes())


def test_opening_uses_treatment_not_pooled_and_per_market_marginal():
    from run_report import study
    sat = study(read("domain_decisions"), "Saturated inventory")
    assert sat["roas"] == pytest.approx(693653071 / 600000000)
    assert sat["cost"] == 5
    assert sat["gain"] == pytest.approx((693653071-662100169)/40e6)
    assert sat["net"] == pytest.approx(sat["gain"]-5)
    assert sat["upper"] < 0
    clean = study(read("domain_decisions"), "Controlled scale")
    assert clean["lower"] > 0 and clean["verdict"] == "APPROVE"


def test_reference_sets_and_pair_denominators():
    from run_report import pairs
    rows = read("heldout_qualitative")["rows"]
    result = pairs(rows)
    assert result["ambiguous"] == ["q22"]
    assert result["all"]["D"] == (11, 12)
    assert result["opposite"]["D"] == (9, 10)
    assert result["opposite"]["C"] == (3, 10)  # q11, q17 and q19 are diagnostic approvals.
    assert result["missed"] == ["q05"]
    with pytest.raises(ValueError, match="pair"):
        pairs(rows[:-1])


def test_absent_captures_stop_build_even_with_complete_summary(tmp_path):
    from run_report import evidence
    with pytest.raises(ValueError, match="q01.*missing_capture"):
        evidence(tmp_path)


def test_inconsistent_summary_stops_build(monkeypatch):
    import run_report
    original = run_report.read
    def altered(name):
        obj = original(name)
        if name == "evaluation_summary":
            obj["qualitative"]["full"]["D"]["acceptable"][0] += 1
        return obj
    monkeypatch.setattr(run_report, "read", altered)
    with pytest.raises(ValueError, match="qualitative summary"):
        run_report.evidence()


def test_standalone_reproducible_and_allowlisted():
    from run_report import evidence
    from presentation.page import render
    data = evidence()
    a = render(data)
    assert a == render(evidence())
    assert all(t in a for t in ("1.16×", "−$4.21", "+$2.78", "23/24", "0/12", "10/11",
                               "9/10", "30.4%", "160/160", "Agent alone", "Math rules",
                               "Defer all", "Math + Gemini", "provisional uncalibrated engineering thresholds",
                               "Matched Counterfactual Pair", "Cookie Cats", "90,189",
                               "specification compliance across 160 synthetic test cases",
                               "non-inferiority not demonstrated: the 95% CI lower bound (-1.328 pp) falls below the -1.0 pp margin, and the whole interval is below zero.",
                               "Proposal 4", "Proposal 3 per-rule breakdown", "did not trip the frozen"))
    assert "breaches the" not in a and "breaches −1.0 pp" not in a
    assert "93.1% probability of overclaim</strong>\n            with 93.1% confidence" not in a
    assert not any(t in a for t in ("https://", "http://", "fetch(", "GEMINI_API_KEY"))
    data["rows"]["q05"]["private"] = "do not embed"
    data["inputs"]["q13"]["interpretation"] = "</script><b>test</b>"
    changed = render(data)
    assert "do not embed" not in changed and "</script><b>" not in changed
    assert "&lt;/script&gt;&lt;b&gt;" in changed


def test_numerical_check_only_calls_read_only_branch(monkeypatch):
    import run_report
    called = []
    monkeypatch.setattr(run_report, "validate", lambda: "validated")
    monkeypatch.setattr(run_report, "numerical", lambda version, verify: called.append((version, verify)))
    monkeypatch.setattr(Path, "write_bytes", lambda *args: pytest.fail("unexpected write"))
    run_report.main(["--verify-numerical"])
    assert called == [("validated", True)]
