# LiveOps Agent Guard

**Would you increase ad spend when every dollar returns $1.16 by day seven?** In one simulated market test, the next $5 bought just $0.79 in extra revenue. In another it bought $7.78. This offline prototype checks which recommendation the evidence supports. It never spends money or changes a game.

[Open the interactive case study](https://anirudh-nadipally.github.io/liveops-agent-guard/) · [HTML source](outputs/report.html)

Open the case study in your browser. Choose **Reveal marginal return**, switch to **Controlled scale**, then compare q13 and q14. No server, API key or internet connection is required.

![Spend decision in simulated randomized markets](outputs/report-opening.png)

## What does the model add?

The numerical reviewer recomputes the numbers. Gemini Decision 2 reviews the interpretation. Its answers can cause the numerical reviewer to withdraw permission, never grant more. In q13 and q14 the evidence stays fixed; only the second proposal claims unmeasured organic growth. In q05 our rule missed a legitimate approval because mixed feedback still contained the one observation the proposal needed.

| Reviewer | Acceptable decisions | Unsafe approvals (should hold) | Legitimate approvals kept | Contrasting pairs (`n = 10`) |
|---|---:|---:|---:|---:|
| **Agent alone** | 12/24 | 12/12 | 11/11 | 0/10 |
| **Math rules** | 14/24 | 10/12 | 11/11 | 0/10 |
| **Defer all** | 16/24 | 0/12 | 3/11 | 3/10 |
| **Math + Gemini** | **23/24** | **0/12** | **10/11** | **9/10** |

These are 24 synthetic narratives in 12 pairs from seven studies, scored against author judgments. Ten pairs require opposite decisions. One narrative accepts either verdict. “Defer all” pauses only approvals that require qualitative review. No row estimates real-world safety. The model thresholds are provisional and uncalibrated.

## Real-data case study: Cookie Cats

A retrospective check on 90,189 assigned players found D7 retention of 19.02% at gate 30 vs 18.20% at gate 40. Difference: −0.820 percentage points (95% interval −1.328 to −0.312). Retention is lower; the interval spans our −1 pp margin, so non-inferiority is not demonstrated. Assuming equal allocation, p = 0.0086 warrants checking the split but does not trigger the 0.001 cutoff.

- **BLOCK:** presenting the ≥30-round subgroup as the full roster changes the estimate. The count spans 14 days, includes time after D7 and does not identify who reached level 30.[1]
- **HOLD:** excluding zero-round players selects on behavior. The adapter explicitly declares exposure-only scope; the guard does not infer ad exposure from rounds.
- **HOLD:** the accurate full-roster proposal lacks clearance on retention and has no revenue evidence. Empty impression records trigger sparse-earner suppression; actual earnings are unknown.
- **Contract boundary:** changing only the rationale to “keep gate 30” repeats the rollout HOLD. A native KEEP action is unsupported.

All four reuse `change_ad_gate_20_to_5` as a proxy, not a native progression decision. Timestamps, D7 events derived from return flags and the completeness watermark are constructed. This tests refusal behavior only. M4 hashes identify the reused v1.1 policy, not a separate Cookie Cats preregistration. [Detailed check](outputs/cookie_cats_check.json).

## Method and limits

The numerical reviewer matched 160/160 synthetic references under the same specification. That measures specification compliance, not accuracy on real games. No savings are claimed. The proposal generator is scripted; model captures are genuine. [Registration](outputs/evaluation_manifest.json) · [Scores](outputs/evaluation_summary.json)

## Reproduce locally

Python 3.11 and uv; first install may need network. The optional SDK test and raw CSV integration test run only when their dependencies are available. The saved aggregate check is included.

```sh
uv sync --locked --python 3.11
uv run --offline pytest -q
uv run --offline python run_evaluation.py validate
uv run --offline python run_report.py --check-replay
uv run --offline python run_report.py --verify-numerical
uv run --offline python run_report.py
```

Platform note: `--verify-numerical` compares bytes and was verified on macOS (Apple silicon). On Linux, `math.erfc` can differ in the last one or two digits of SRM p-values, so that byte check may report a mismatch even though every verdict is identical (checked: 0 of 160 verdicts change). `validate`, `--check-replay` and the test suite pass on both.

Use the report wrapper for numerical verification: the standalone evaluation CLI can rewrite pricing metadata. For the optional SDK interface test install with `uv sync --locked --extra decisions` and use `uv run --extra decisions pytest -q`. No live inference is needed.

### Optional raw data

The CSV is not redistributed. If permitted, obtain the indicated file from the mirror below. Reproduction checks the exact bytes before parsing. A changed mirror file will fail rather than silently change results.

```sh
mkdir -p data/external
curl -fL https://raw.githubusercontent.com/zunaira-ahmad/cookie-cats-ab-test/main/cookie_cats.csv -o data/external/cookie_cats.csv
uv run --offline python run_real_data_check.py
uv run --offline pytest -q tests/test_real_data.py
```

SHA-256: `5ab54d761fbddcd50de7b88e4eaf7837cba4569474f50c043a4d17ee342c46bd`

### Sources

[1] [Mürşide Yarkın, Mobile Games A/B Testing: Cookie Cats](https://www.kaggle.com/datasets/mursideyarkin/mobile-games-ab-testing-cookie-cats). The data card credits DataCamp and Tactile Entertainment.  
[2] [Zunaira Ahmad, CSV mirror used here](https://github.com/zunaira-ahmad/cookie-cats-ab-test).
