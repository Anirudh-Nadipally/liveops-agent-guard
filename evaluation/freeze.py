"""Registration is independent of all holdout outcomes. No simulation or SDK dependency."""
import json
import hashlib
import tomllib
from dataclasses import asdict
from pathlib import Path

from guard.qualitative.contract import digest, MODEL, RUBRIC, QUESTIONS
from guard.qualitative.policy import Thresholds
from .numerical import designs, SCOPE
from .scoring import DEFINITIONS

OUT = Path("outputs")
MANIFEST = OUT/"evaluation_manifest.json"
SEEDS = list(range(701,711))


def encode(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, allow_nan=False, ensure_ascii=False)+"\n").encode()


def manifest():
    paths = [Path(n) for n in ("pyproject.toml","uv.lock","run_all.py",
                                "run_qualitative.py","run_evaluation.py","tests/test_evaluation.py")]
    for root in ("guard","evaluation"):
        paths += [p for p in Path(root).rglob("*") if p.suffix in (".py",".sql",".json")]
    hashes = {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}
    packages = {p["name"]:p["version"] for p in tomllib.loads(Path("uv.lock").read_text())["package"]}
    thresholds = dict(cap_micros=1500000000, mature_per_arm=500, positive_events=10, srm_p=.001,
                      expected_per_cell=5, z=1.96, retention_floor=-.01, gate_revenue_floor=0,
                      completion_floor=0, board_revenue_floor=-1000, binary_tolerance=.0001, money_tolerance=1,
                      request_fill_render=[.8,.7,.8], upstream=100, spatial_coverage=.9, near=.01,
                      attempts=100, errors=20, markets_per_arm=30, net_floor=0, payback=1,
                      weights={"US":.5,"IN":.5}, hours=[24,48,168,192], qualitative=asdict(Thresholds()),
                      binary_scoring_threshold=.5)
    # Enumerate every parameter cell without instantiating a single reserved seed.
    cells = [[{k:c[k] for k in ("family","name","params")} for c in designs(0,i)]
             for i in range(len(SEEDS))]
    return dict(protocol="M4-v1", synthetic=True, hashes=hashes, seeds=SEEDS, thresholds=thresholds,
                versions=dict(gate="v1.1", domain="v2", qualitative="qualitative-v1", rubric=RUBRIC,
                              model=MODEL, sdk=packages["google-genai"], api="v1beta",
                              python="3.11", duckdb=packages["duckdb"]),
                questions=QUESTIONS, scopes=SCOPE, parameters_by_seed_order=cells,
                streams="Within each seed block consume Random(seed).getrandbits widths 63,64,64 per row for stream, study and proposal.",
                arms=dict(A="M1 positive reported contrast only, otherwise HOLD. M2 follows the explicit submitted action.",
                          B="Frozen quantitative review", C="B except HOLD any material approval",
                          D="B for pure numerical submissions. Qualitative D requires valid held-out replay."),
                reference="Author specification reconstruction from raw facts. No independent human adjudication.",
                metrics=DEFINITIONS, dependence="Report by seed and source study. No IID tests or pooled synthetic savings.")


def register():
    with MANIFEST.open("xb") as f:
        f.write(encode(manifest()))


def validate(path=MANIFEST):
    data = json.loads(path.read_bytes())
    if digest(data) != digest(manifest()):
        raise ValueError("Frozen evaluation manifest mismatch. Restore the registered files.")
    return digest(data)
