"""Data-only Stage 4 adapter and versioned network scenario policies."""

import hashlib
import json
import math
import random
import zipfile
from pathlib import Path, PurePosixPath

OPERATIONS = ["initial_response_s", *(f"command_{i}_s" for i in range(1, 6))]
PROFILES = {
    "controlled": ("Controlled research", "Protocol: fixed 1,500 ms"),
    "reference": ("Reference trace replay", "See source and validation status"),
    "moderate": ("Moderate congestion", "Assumed 2× total response delay"),
    "severe": ("Severe congestion", "Assumed 4× total response delay"),
    "intermittent": ("Intermittent connectivity", "Assumed interruption and recovery"),
    "unavailable": ("Service unavailable", "Assumed continuous outage"),
    "custom": ("Custom scenario", "Researcher-defined assumptions"),
    "fixture": ("Deterministic demonstration", "Synthetic fixture for diagnostics"),
    "intelligent": ("Stage 4C intelligent network", "Provisional whole-session traces and assumed network conditions"),
}
MAX_PROFILE_BYTES = 4_000_000
FIXTURE_TRACE = [800, 450, 550, 650, 450, 700]


def number(value, name, low=0, high=600_000):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{name} must be a finite number between {low} and {high}.")
    return value


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def profile_bytes(path):
    path = Path(path)
    if path.is_dir():
        matches = sorted(path.rglob("ussd_runtime_profile.json"))
        if len(matches) != 1:
            raise ValueError("Select a directory with exactly one ussd_runtime_profile.json.")
        path = matches[0]
    if path.suffix.lower() != ".zip":
        with path.open("rb") as source:
            return source.read(MAX_PROFILE_BYTES + 1)
    with zipfile.ZipFile(path) as archive:
        matches = [entry for entry in archive.infolist()
                   if PurePosixPath(entry.filename).name == "ussd_runtime_profile.json"]
        if len(matches) != 1 or matches[0].file_size > MAX_PROFILE_BYTES:
            raise ValueError("Select a ZIP with one Stage 4 runtime JSON under 4 MB.")
        with archive.open(matches[0]) as source:
            return source.read(MAX_PROFILE_BYTES + 1)


class Model:
    @classmethod
    def load_profile(cls, path):
        raw = profile_bytes(path)
        if len(raw) > MAX_PROFILE_BYTES:
            raise ValueError("Runtime JSON exceeds 4 MB.")
        return cls(json.loads(raw, parse_constant=reject_constant), hashlib.sha256(raw).hexdigest())

    def __init__(self, data, checksum):
        if not isinstance(data, dict) or data.get("units") != "ms" or data.get("schema_version") != "1.0":
            raise ValueError("Expected Stage 4 schema 1.0 with units ms.")
        if data.get("measurement_scope") != "end_to_end_USSD_command_response":
            raise ValueError("Expected end-to-end USSD response timing.")
        if data.get("operation_order") != OPERATIONS:
            raise ValueError("Expected one establishment delay and five ordered command delays.")
        for field in ("source", "validation"):
            if not isinstance(data.get(field), dict):
                raise ValueError(f"Missing {field} metadata.")
        if not isinstance(data.get("status"), str) or not isinstance(data["source"].get("label"), str):
            raise ValueError("Model status and source label are required.")
        self.kind = data.get("model_type")
        if self.kind == "empirical_session_replay":
            self.traces = data.get("traces_ms")
            if not isinstance(self.traces, list) or not self.traces:
                raise ValueError("At least one complete trace is required.")
            for trace in self.traces:
                if not isinstance(trace, list) or len(trace) != len(OPERATIONS):
                    raise ValueError("A trace must contain six delays.")
                for delay in trace:
                    number(delay, "Trace delay")
        elif self.kind in ("empirical", "lognormal", "gamma"):
            self.parameters = data.get("distributions")
            if not isinstance(self.parameters, dict):
                raise ValueError("Missing distributions.")
            for name in ("session_establishment", "menu_response"):
                parameters = self.parameters.get(name)
                if not isinstance(parameters, dict) or parameters.get("kind") != self.kind:
                    raise ValueError(f"Missing {name} distribution.")
                if self.kind == "empirical":
                    samples = parameters.get("samples_ms")
                    if not isinstance(samples, list) or not samples:
                        raise ValueError("Missing empirical samples.")
                    for delay in samples:
                        number(delay, "Empirical delay")
                else:
                    number(parameters.get("shape"), "Shape", 0.000001, 100_000)
                    number(parameters.get("scale_ms"), "Scale in ms", 0.000001)
                    number(parameters.get("loc_ms", 0), "Location in ms")
        else:
            raise ValueError("Unsupported model type.")
        self.metadata = {key: data[key] for key in (
            "schema_version", "model_type", "units", "status", "measurement_scope", "source", "validation"
        )}
        self.metadata["limitations"] = data.get("limitations", [])
        self.metadata["checksum_sha256"] = checksum

    def start_session(self, seed):
        rng = random.Random(seed)
        if self.kind == "empirical_session_replay":
            return list(rng.choice(self.traces))
        return [self.sample(rng, "session_establishment"), *(
            self.sample(rng, "menu_response") for _ in OPERATIONS[1:]
        )]

    def sample(self, rng, name):
        params = self.parameters[name]
        if self.kind == "empirical":
            return rng.choice(params["samples_ms"])
        shape, scale = params["shape"], params["scale_ms"]
        if self.kind == "gamma":
            delay = rng.gammavariate(shape, scale)
        else:
            try:
                delay = rng.lognormvariate(math.log(scale), shape)
            except OverflowError:
                raise ValueError("Sample exceeded the runtime delay range.") from None
        return number(delay + params.get("loc_ms", 0), "Sampled delay")


def reject_constant(value):
    raise ValueError(f"Invalid numeric constant: {value}")


def configuration(spec, model, recorded=None):
    mode = spec.get("mode", "controlled")
    if mode not in ("controlled", "realistic", "diagnostic"):
        raise ValueError("Unknown operating mode.")
    if recorded is not None:
        if mode != "diagnostic":
            raise ValueError("Recorded traces require diagnostic mode.")
        config = dict(recorded, mode=mode, profile="recorded", countdown=spec.get("countdown") is True)
        config["version"] = f'replay-1-{digest(config)[:12]}'
        return config
    timeout = spec.get("timeout", 30)
    if type(timeout) is not int or timeout not in (30, 45, 60):
        raise ValueError("The inactivity timeout must be 30, 45 or 60 seconds.")
    if mode == "controlled":
        return {
            "mode": mode, "profile": "controlled", "timeout_ms": timeout * 1000,
            "overall_ms": 0, "gateway_ms": 0, "application_ms": 0, "failure_rate": 0,
            "multiplier": 1, "payment": "success", "settlement_ms": 0, "reversal_ms": 0,
            "countdown": False, "version": "controlled-1",
            "model": {"status": "fixed_research_protocol", "units": "ms", "response_delay_ms": 1500,
                      "checksum_sha256": digest({"policy": "controlled-1", "delay_ms": 1500})},
        }

    profile = spec.get("profile", "reference")
    if not isinstance(profile, str) or profile not in PROFILES or profile == "controlled":
        raise ValueError("Choose an emulation or demonstration profile.")
    if profile == "fixture" and mode != "diagnostic":
        raise ValueError("The deterministic fixture requires diagnostic mode.")
    multiplier = {"moderate": 2, "severe": 4}.get(profile, 1)
    failure_rate = {"intermittent": 0.3, "unavailable": 1}.get(profile, 0)
    recovery_ms = 12_000 if profile == "intermittent" else 0
    if profile == "custom":
        multiplier = number(spec.get("multiplier", 1), "Congestion multiplier", 0.05, 20)
        failure_rate = number(spec.get("failure_rate", 0), "Interruption probability", 0, 1)
        recovery_ms = number(spec.get("recovery_ms", 0), "Recovery delay", 0, 120_000)
    payment = spec.get("payment", "success")
    if payment not in ("success", "failed", "pending_success", "pending_failed"):
        raise ValueError("Choose a valid payment scenario.")
    config = {
        "mode": mode, "profile": profile, "timeout_ms": timeout * 1000, "multiplier": multiplier,
        "failure_rate": failure_rate, "recovery_ms": recovery_ms,
        "overall_ms": number(spec.get("overall_ms", 180_000), "Overall limit", 0, 3_600_000),
        "gateway_ms": number(spec.get("gateway_ms", 8000), "Gateway limit"),
        "application_ms": number(spec.get("application_ms", 6000), "Application response limit"),
        "payment": payment, "settlement_ms": number(spec.get("settlement_ms", 4000), "Settlement delay"),
        "reversal_ms": number(spec.get("reversal_ms", 0), "Reversal delay"),
        "countdown": mode == "diagnostic" and spec.get("countdown") is True,
        "model": model.metadata if profile != "fixture" else {
            "status": "demonstration_only", "units": "ms", "checksum_sha256": digest(FIXTURE_TRACE)
        },
        "scenario_provenance": "hypothetical where configured; no learned failures, caps or payment timing",
    }
    config["version"] = f'emulation-1-{digest(config)[:12]}'
    return config


class TraceExhausted(ValueError):
    pass


def plan_operation(config, trace, seed, index, now, started):
    profile = config["profile"]
    if profile == "recorded":
        if index >= len(trace):
            raise TraceExhausted
        return trace[index]
    if profile == "controlled":
        return {"target_ms": 1500, "wait_ms": 1500, "fault": None}
    if index >= len(trace):
        raise TraceExhausted
    target = round(trace[index] * config["multiplier"])
    fault = None
    if profile == "unavailable":
        fault = "unavailable"
    elif not config["recovery_ms"] or now - started < config["recovery_ms"]:
        if random.Random(f"{seed}/network/{index}").random() < config["failure_rate"]:
            fault = "interrupted"
    limits = [(config["gateway_ms"], "gateway_limit")]
    if index:
        limits.append((config["application_ms"], "application_limit"))
    wait = target
    for limit, reason in limits:
        if limit and limit <= wait:
            wait, fault = limit, reason
    return {"target_ms": target, "wait_ms": wait, "fault": fault}
