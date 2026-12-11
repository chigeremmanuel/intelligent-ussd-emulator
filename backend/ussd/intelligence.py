"""Adapter for the reviewed Stage 4C data contract and portable runtime."""

import copy
import csv
import hashlib
import json
import math
import random
import re
import statistics
from pathlib import Path

from .model import OPERATIONS, canonical, digest, number, reject_constant

try:
    from .artifacts.stage4c.intelligence_runtime import IntelligenceSession, NetworkEnvironment, severity
except ModuleNotFoundError as exc:
    if exc.name not in {f"{__package__}.artifacts", f"{__package__}.artifacts.stage4c",
                        f"{__package__}.artifacts.stage4c.intelligence_runtime"}:
        raise
    IntelligenceSession = NetworkEnvironment = severity = None

ARTIFACTS = Path(__file__).resolve().parent / "artifacts"
STAGE4C = ARTIFACTS / "stage4c"
REFERENCE = ARTIFACTS / "stage1_4" / "ussd_runtime_profile.json"
PROFILE = STAGE4C / "intelligence_profile.json"
PROFILE_LIMIT = 1_000_000
STATUS = "Provisional infrastructure intelligence — internally evaluated, independent real-world validation pending."
STATES = ("normal", "degraded", "severe")
FEATURES = ["log_delay_over_1000", "positive_log_delay", "signal_strength_anomaly", "unexpected_ussd_response"]
TARGETS = ("label", "multiple_session_terminations")
PRESETS = {
    "automatic": "Automatic Markov network",
    "stable": "Stable normal network",
    "gradual": "Gradually degrading network",
    "degraded": "Persistent degraded network",
    "severe": "Severe conditions",
    "temporary": "Temporary interruption",
    "intermittent": "Intermittent connectivity",
    "recovery": "Recovery from severe conditions",
    "connection_deadline": "Connection deadline exceeded",
    "application_deadline": "Application deadline exceeded",
    "custom": "Custom network scenario",
}
SEQUENCES = {
    "stable": ["normal"], "degraded": ["degraded"], "severe": ["severe"],
    "gradual": ["normal", "normal", "degraded", "degraded", "severe"],
    "recovery": ["severe", "severe", "degraded", "normal"],
    "temporary": ["degraded", "normal"], "intermittent": ["degraded"],
    "connection_deadline": ["normal"], "application_deadline": ["normal"],
}
ALERT_DEFAULTS = {"elevated": 25, "severe": 70, "degradation": 45, "overhead_ms": 100, "interruption": 0.05}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def state_tuple(data):
    """Restore a JSON-encoded random.Random state without deserializing executable objects."""
    return (data[0], tuple(data[1]), data[2])


def matrix(value):
    if not isinstance(value, list) or len(value) != len(STATES):
        raise ValueError("The transition matrix must have three rows.")
    for row in value:
        if not isinstance(row, list) or len(row) != len(STATES):
            raise ValueError("Each transition row must have three probabilities.")
        for probability in row:
            number(probability, "Transition probability", 0, 1)
        if abs(sum(row) - 1) > 1e-8:
            raise ValueError("Each transition row must sum to one.")
    return value


def validate(data):
    if not isinstance(data, dict):
        raise ValueError("Expected a Stage 4C profile object.")
    canonical(data)
    try:
        if (data["schema_version"] != "1.0" or data["provenance"] != "engineering_prototype_only"
                or data["scenario_provenance"] != "assumed_not_learned"
                or data["independent_validation"] != "not_performed"):
            raise ValueError("Unsupported Stage 4C schema or provenance declarations.")
        if not re.fullmatch(r"[a-f0-9]{64}", data["source_profile_sha256"]):
            raise ValueError("A Stage 4 source profile checksum is required.")
        if (not isinstance(data["source_profile_status"], str) or not data["source_profile_status"]
                or not isinstance(data["limitations"], list)
                or any(not isinstance(item, str) for item in data["limitations"])):
            raise ValueError("Source status and model limitations are required.")
        if data["operations"] != OPERATIONS or data["states"] != list(STATES) or data["initial_state"] not in STATES:
            raise ValueError("Unexpected operation order or network states.")
        if data["controlled_delay_ms"] != 1500:
            raise ValueError("Controlled latency must be 1,500 ms.")
        number(data["ewma_alpha"], "EWMA alpha", 0.000001, 1)
        matrix(data["transition_matrix"])
        traces = data["traces_ms"]
        if not isinstance(traces, list) or not traces:
            raise ValueError("At least one complete reference trace is required.")
        for row in traces:
            if not isinstance(row, list) or len(row) != len(OPERATIONS):
                raise ValueError("Reference traces must contain six millisecond observations.")
            for item in row:
                number(item, "Reference delay in milliseconds", 0.000001, 30_000)
        for index, operation in enumerate(OPERATIONS):
            values = [row[index] for row in traces]
            reference = data["reference"][operation]
            expected = {"n": len(values), "min_ms": min(values), "median_ms": statistics.median(values),
                        "max_ms": max(values)}
            for key, value in expected.items():
                if type(reference[key]) not in (int, float) or not math.isclose(reference[key], value, abs_tol=1e-8):
                    raise ValueError(f"Inconsistent {operation} reference {key}.")
        for state in STATES:
            scenario = data["scenarios"][state]
            number(scenario["multiplier"], "Latency multiplier", 0.05, 20)
            number(scenario["interruption_probability_per_request"], "Interruption probability", 0, 1)
        if data["bank_timeout_model"]["validation_gate_pass"] is not False:
            raise ValueError("The synthetic banking timeout model must remain disabled.")
        if set(data["synthetic_models"]) != set(TARGETS):
            raise ValueError("Unexpected synthetic model targets.")
        for classifier in data["synthetic_models"].values():
            if (classifier["features"] != FEATURES or len(classifier["coefficients"]) != len(FEATURES)
                    or type(classifier["validation_gate_pass"]) is not bool
                    or classifier["provenance"] != "synthetic_contemporaneous_cooccurrence_only"):
                raise ValueError("Unsupported synthetic feature contract.")
            for value in [classifier["intercept"], *classifier["coefficients"]]:
                number(value, "Classifier coefficient", -1000, 1000)
            low, high = classifier["delay_range_ms"]
            number(low, "Classifier minimum delay", 0.000001)
            number(high, "Classifier maximum delay", low)
    except (KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError("Malformed Stage 4C profile fields.") from exc
    return data


def profile(raw):
    if len(raw) > PROFILE_LIMIT:
        raise ValueError("Stage 4C JSON exceeds 1 MB.")
    return validate(json.loads(raw, parse_constant=reject_constant))


def metadata(data, checksum, bundled):
    matched = False
    if REFERENCE.is_file():
        raw_reference = REFERENCE.read_bytes()
        matched = data["source_profile_sha256"] == sha(raw_reference)
        if matched and data["traces_ms"] != json.loads(raw_reference)["traces_ms"]:
            raise ValueError("The trace values differ from the claimed bundled Stage 4 source.")
    result = {
        "checksum": checksum, "schema_version": data["schema_version"], "status": STATUS,
        "reference_sample_count": len(data["traces_ms"]), "reference_status": data.get("source_profile_status"),
        "independent_validation": data["independent_validation"], "source_profile_sha256": data["source_profile_sha256"],
        "matches_bundled_stage4": matched,
        "runtime_sha256": sha((STAGE4C / "intelligence_runtime.py").read_bytes()),
        "source": "Supplied Stage 4C archive" if bundled else "Researcher-imported Stage 4C JSON",
        "scenario_provenance": data["scenario_provenance"], "limitations": data.get("limitations", []),
        "evaluation": [], "validation_report": None, "classifier_provenance": "Synthetic co-occurrence only",
        "bank_timeout_operational_use": False, "repeated_termination_operational_use": False,
        "missing_artifacts": [path.name for path in (REFERENCE, STAGE4C / "model_evaluation.csv",
                             STAGE4C / "intelligence_validation_report.json") if not path.is_file()],
    }
    if bundled:
        evaluation = STAGE4C / "model_evaluation.csv"
        validation = STAGE4C / "intelligence_validation_report.json"
        if evaluation.is_file():
            with evaluation.open(encoding="utf-8", newline="") as file:
                result["evaluation"] = [row for row in csv.DictReader(file) if row["split"] == "test"]
        if validation.is_file():
            result["validation_report"] = json.loads(validation.read_bytes())
    return result


def scenario(spec, data, mode):
    selection = spec.get("intelligence", {})
    if not isinstance(selection, dict):
        raise ValueError("Expected an intelligence scenario object.")
    name = selection.get("environment", "lab")
    preset = selection.get("preset", "automatic")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", name):
        raise ValueError("Network name must contain 1–36 letters, digits, hyphens or underscores.")
    if not isinstance(preset, str) or preset not in PRESETS:
        raise ValueError("Choose an intelligence scenario.")
    seed = spec.get("seed")
    seed = 42 if seed is None else seed
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ValueError("Network seed must be an integer from 0 to 4294967295.")
    forced = selection.get("forced_state")
    if forced is not None and (mode != "diagnostic" or forced not in STATES):
        raise ValueError("Manual network state requires diagnostic mode.")
    policy = selection.get("transition_policy", "session")
    if policy not in ("session", "request"):
        raise ValueError("Choose session or request transitions.")
    if preset in ("gradual", "recovery"):
        policy = "request"
    sequence = [forced] if forced else SEQUENCES.get(preset, [])
    states = copy.deepcopy(data["scenarios"])
    if preset == "custom":
        multiplier = selection.get("multiplier")
        hazard = selection.get("interruption_probability")
        for config in states.values():
            if multiplier is not None:
                config["multiplier"] = number(multiplier, "Latency multiplier", 0.05, 20)
            if hazard is not None:
                config["interruption_probability_per_request"] = number(hazard, "Interruption probability", 0, 1)
    transitions = matrix(selection.get("matrix", data["transition_matrix"]))
    alerts = dict(ALERT_DEFAULTS)
    configured = selection.get("alerts", {})
    if not isinstance(configured, dict) or set(configured) - set(alerts):
        raise ValueError("Unknown alert threshold.")
    for key, value in configured.items():
        alerts[key] = number(value, key, 0, {"overhead_ms": 60_000, "interruption": 1}.get(key, 100))
    if alerts["elevated"] > alerts["severe"]:
        raise ValueError("The severe threshold must be at least the elevated threshold.")
    cadence = 5 if preset == "intermittent" else selection.get("interruption_every", 0)
    if type(cadence) is not int or not 0 <= cadence <= 10_000 or (cadence and preset not in ("custom", "intermittent")):
        raise ValueError("Scheduled interruptions require a custom or intermittent scenario.")
    return {"environment": name, "preset": preset, "seed": seed, "transition_policy": policy, "sequence": sequence,
            "matrix": transitions, "states": states, "alerts": alerts, "interruption_every": cadence,
            "temporary_first_request": preset == "temporary",
            "provenance": "assumed_not_learned; request-level changes and scripted faults are application extensions"}


class Adapter:
    def __init__(self):
        self.prototype = None
        self.cache = {}
        self.available = NetworkEnvironment is not None
        if self.available and PROFILE.is_file():
            try:
                profile(PROFILE.read_bytes())
                # This is the reviewed vendored source. Runtime imports accept JSON data only.
                self.prototype = NetworkEnvironment(PROFILE, seed=42)
            except (ValueError, OSError):
                # Network initialization publishes the more specific validation error.
                pass

    def environment(self, key, data, config):
        if key not in self.cache:
            payload = {**data, "transition_matrix": config["matrix"], "scenarios": config["states"]}
            # Reuse the vendor environment's public behavior with persisted, validated model data.
            env = copy.copy(self.prototype) if self.prototype is not None else NetworkEnvironment.__new__(NetworkEnvironment)
            env.p, env.ops, env.traces, env.states = payload, data["operations"], data["traces_ms"], data["states"]
            env.state, env.rng = data["initial_state"], random.Random(config["seed"])
            self.cache[key] = env
        return self.cache[key]

    @staticmethod
    def dump(session):
        return canonical({"state": session.state, "trace": session.trace,
                          "rng": session.rng.getstate(), "index": session.index, "ewma": session.ewma})

    @staticmethod
    def restore(data, config, checkpoint, mode):
        saved = json.loads(checkpoint)
        generator = random.Random()
        generator.setstate(state_tuple(saved["rng"]))
        settings = {**data, "scenarios": config["states"]}
        session = IntelligenceSession(settings, mode, saved["state"], saved["trace"], generator)
        session.index, session.ewma = saved["index"], saved["ewma"]
        return session

    @staticmethod
    def reference(data, operation):
        if operation in data["reference"]:
            return data["reference"][operation]["median_ms"]
        return statistics.median(value for row in data["traces_ms"] for value in row[1:])

    @staticmethod
    def security(data, delay=None, signal=None, unexpected=None, fixture=False):
        features = {
            "log_delay_over_1000": "observed_compatible" if delay and fixture else "not_confirmed_compatible",
            "positive_log_delay": "observed_compatible" if delay and fixture else "not_confirmed_compatible",
            "signal_strength_anomaly": "synthetic_fixture" if fixture and signal is not None else "unavailable_radio",
            "unexpected_ussd_response": "synthetic_fixture" if fixture and unexpected is not None else "unavailable_independent_observer",
        }
        result = {"status": "insufficient_features", "feature_availability": features, "scores": {},
                  "provenance": "synthetic_contemporaneous_cooccurrence_only", "advisory": True,
                  "explanation": "Live handset telemetry lacks compatible radio and independently observed response flags."}
        if not fixture:
            return result
        delay = number(delay, "Fixture delay", 0.000001)
        if any(type(flag) not in (bool, int) or flag not in (0, 1) for flag in (signal, unexpected)):
            raise ValueError("Explicit synthetic radio and unexpected response flags are required.")
        instance = IntelligenceSession(data, "diagnostic", "normal", None, random.Random(0))
        scores = instance.synthetic_scores(delay, signal, unexpected)
        log_delay = math.log(delay / 1000)
        vector = [log_delay, max(log_delay, 0), signal, unexpected]
        result.update(status="synthetic_diagnostic" if any(value is not None for value in scores["scores"].values())
                      else "outside_training_range_or_gate", scores=scores["scores"], explanation=scores["status"],
                      contributions={key: {"intercept": classifier["intercept"],
                                           **{name: value * coefficient for name, value, coefficient in
                                              zip(FEATURES, vector, classifier["coefficients"])}}
                                     for key, classifier in data["synthetic_models"].items()
                                     if scores["scores"][key] is not None})
        return result
