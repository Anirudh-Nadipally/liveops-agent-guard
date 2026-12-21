"""An explicit live boundary and a local content-addressed Decisions replay store."""
import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

from .contract import canonical, digest, valid

ORIGIN = "google-genai/decisions.create/live"
TOKENS = ("initial_input_tokens", "total_input_tokens", "total_output_tokens", "total_tokens",
          "total_thought_tokens", "total_cached_tokens", "total_tool_use_tokens")


def key_from_environment():
    return os.environ.get("GEMINI_API_KEY")


def ask(client, data, timeout):
    shared = canonical(data["input"])
    start = perf_counter()
    response = client.decisions.create(model=data["model"], input=shared,
                                       questions=data["questions"], timeout=timeout)
    latency = perf_counter() - start
    if getattr(response.prompt_feedback, "block_reason", None) or not response.answers:
        raise ValueError
    raw = response.answers
    if raw.keys() != data["questions"].keys():
        raise ValueError
    c, n, s = (raw[k] for k in ("frustration_cause", "causal_overclaim", "ambiguity_severity"))
    batch = {
        "frustration_cause": dict(type=c.type, choice=c.choice, probabilities=c.probabilities,
                                  confidence=c.confidence),
        "causal_overclaim": dict(type=n.type, p_yes=n.noul, confidence=n.confidence),
        "ambiguity_severity": dict(type=s.type, score=s.score, probabilities=s.probabilities,
                                   confidence=s.confidence, legend=s.legend),
    }
    if not valid(batch):
        raise ValueError
    usage = {k: v for k in TOKENS if (v := getattr(response.usage, k, None)) is not None}
    return batch, usage, latency


def invoke(data, timeout):
    key = key_from_environment()
    if not key:
        raise MissingKey
    import google.genai as genai
    from google.genai import types

    options = types.HttpOptions(api_version="v1beta", timeout=timeout * 1000,
                                retry_options=types.HttpRetryOptions(attempts=1))
    with genai.Client(api_key=key, vertexai=False, http_options=options) as client:
        return *ask(client, data, timeout), genai.__version__


class MissingKey(Exception):
    pass


def unavailable(error):
    return {"status": "unavailable", "error": error}


def matches(meta, data):
    """Check binding and whitelist metadata before allowing it into a trace."""
    expected = dict(origin=ORIGIN, status="success", digest=digest(data), model=data["model"],
                    rubric=data["rubric"])
    if not isinstance(meta, dict) or meta.keys() != expected.keys() | {
            "timestamp", "latency_seconds", "sdk_version", "usage"}:
        return False
    dt = datetime.fromisoformat(meta["timestamp"])
    latency, usage = meta["latency_seconds"], meta["usage"]
    return (all(meta[k] == v for k, v in expected.items())
            and dt.tzinfo == timezone.utc and type(latency) in (int, float)
            and latency >= 0 and math.isfinite(latency)
            and re.fullmatch(r"\d+\.\d+\.\d+", meta["sdk_version"])
            and isinstance(usage, dict) and usage.keys() <= set(TOKENS)
            and all(type(v) is int and v >= 0 for v in usage.values()))


def replay(path, data):
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(record, dict) and record.keys() == {"capture", "answers"}
                and matches(record["capture"], data) and valid(record["answers"])):
            return dict(status="replay", **record)
    except FileNotFoundError:
        return unavailable("missing_capture")
    except (OSError, ValueError, TypeError, OverflowError):
        pass
    return unavailable("invalid_capture")


@dataclass
class Session:
    mode: str
    directory: Path = Path("captures/decisions")
    max_requests: int = 0
    timeout: int = 20
    attempts: int = field(default=0, init=False)

    def __post_init__(self):
        if self.mode not in ("deterministic", "replay", "live") or not 1 <= self.timeout <= 120:
            raise ValueError("Invalid review mode or timeout")
        if self.mode == "live" and not 1 <= self.max_requests <= 20:
            raise ValueError("Live capture requires --max-requests between 1 and 20")

    def get(self, data):
        if self.mode == "deterministic":
            return {"status": "disabled"}
        path = self.directory / (digest(data) + ".json")
        cached = replay(path, data)
        if self.mode != "live" or cached["status"] == "replay":
            return cached
        if self.attempts >= self.max_requests:
            return unavailable("request_limit")
        self.attempts += 1
        try:
            answers, usage, latency, version = invoke(data, self.timeout)
        except MissingKey:
            return unavailable("missing_key")
        except ImportError:
            return unavailable("missing_sdk")
        except (AttributeError, ValueError, TypeError, KeyError):
            return unavailable("invalid_response")
        except Exception:
            # Provider errors may include request details. Never serialize them.
            return unavailable("provider_error")
        meta = dict(origin=ORIGIN, status="success", digest=digest(data), model=data["model"],
                    rubric=data["rubric"], sdk_version=version, usage=usage,
                    timestamp=datetime.now(timezone.utc).isoformat(), latency_seconds=latency)
        if not matches(meta, data) or not valid(answers):
            return unavailable("invalid_response")
        record = dict(capture=meta, answers=answers)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
                f.write(canonical(record) + "\n")
            Path(f.name).replace(path)
        except OSError:
            return unavailable("capture_write_failed")
        return dict(status="live", **record)
