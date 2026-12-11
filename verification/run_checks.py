"""Run acceptance and regression tests and write evidence from their actual results."""

import csv
import io
import json
import platform
import sqlite3
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

A = "test_artifact_lineage_and_model_evidence"
B = "test_profile_validation_and_model_replacement"
C = "test_forced_states_and_deterministic_targets"
D = "test_persistent_markov_transitions_and_restart"
E = "test_temporary_interruption_recovery_and_interruption_cadence"
F = "test_within_session_script_and_recorded_replay"
G = "test_within_session_markov_extension_and_gradual_preset"
H = "test_live_anomaly_degradation_and_alert_deduplication"
I = "test_infrastructure_risk_and_early_deadlines"
J = "test_unexpected_deadline_and_scheduling_overhead"
K = "test_synthetic_feature_abstention_and_advisory_use"
L = "test_stage5b_real_time_plan_and_live_monitoring"
M = "test_operations_idempotency_and_late_or_stale_actions"
N = "test_shared_network_concurrent_isolated_sessions"
O = "test_controlled_protocol_and_formal_record_isolation"
P = "test_intelligent_authorization_settles_after_session_disconnect"
Q = "test_stage5b_authorized_diagnostics_and_export_bundle"
R = "test_runtime_exports_and_empty_denominators"
S = "test_missing_stage4c_profile_leaves_controlled_available"

REQUIREMENTS = [
    ("Load supplied intelligence profile", (A,)),
    ("Validate model configuration and metadata", (A, B)),
    ("Reject invalid latency and malformed parameters", (B,)),
    ("Reproduce deterministic scenarios with a fixed seed", (C, F)),
    ("Preserve original Stage 1–4 artifacts", (A,)),
    ("Generate normal conditions", (C,)),
    ("Generate degraded conditions", (C,)),
    ("Generate severe conditions", (C,)),
    ("Maintain conditions across sessions", (D,)),
    ("Reproduce state transitions", (D,)),
    ("Execute configured interruptions", (E,)),
    ("Execute recovery scenarios", (E, F)),
    ("Validate optional within-session transitions", (F, G)),
    ("Calculate response anomaly scores", (H,)),
    ("Scope termination probability to a conditional request", (I, J)),
    ("Calculate degradation scores", (H,)),
    ("Detect sustained deterioration", (H,)),
    ("Detect expected infrastructure deadline misses", (I,)),
    ("Abstain when compatible classifier inputs are missing", (K,)),
    ("Disable operational use of unsupported classifiers", (A, K)),
    ("Apply generated delays to actual HTTP responses", (L,)),
    ("Measure actual elapsed time independently", (L, J)),
    ("Prevent end-to-end latency double-counting", (C, L)),
    ("Enforce infrastructure deadlines", (I, J, L)),
    ("Reject late or stale operations", (M,)),
    ("Deduplicate model operations on retries", (M,)),
    ("Keep participant sessions independent", (N, "test_invitation_owner_language_and_researcher_auth")),
    ("Support concurrent independent sessions", (N, "test_stage5b_concurrent_real_time_handsets")),
    ("Preserve 1,500 ms controlled latency", (O, "test_controlled_transfer_waits_for_every_operation_and_exports")),
    ("Preserve 30/45/60 second timeouts", (O, "test_controlled_timeout_boundaries_and_visible_start")),
    ("Suppress controlled infrastructure interruptions", (O,)),
    ("Prevent automatic changes to controlled treatment", (O,)),
    ("Measure human response separately", (O,)),
    ("Keep started trial configurations immutable", (B, O)),
    ("Exclude non-study records from formal counters", (O,)),
    ("Preserve payment authentication", (P, "test_invalid_inputs_review_correction_and_pin_lock")),
    ("Prevent duplicate transfers", (P, "test_success_has_five_prompts_and_idempotent_ledger")),
    ("Settle payments independently of handset state", (P, "test_pending_success_survives_restart_then_reverses_once")),
    ("Protect researcher operations", (Q, "test_researcher_access_and_origin")),
    ("Exclude PINs and authentication secrets from records", (P,)),
    ("Publish actual runtime dashboard data", (L, R)),
    ("Update monitoring data from scheduled to observed", (L,)),
    ("Persist network-state history", (D, R)),
    ("Persist observations", (H, R)),
    ("Create and deduplicate alerts", (H, J)),
    ("Export Stage 5B datasets", (Q, R)),
    ("Preserve Stage 5A exports and records", (Q, R, S)),
    ("Expose model provenance and validation limitations", (A, Q)),
    ("Handle missing Stage 4C profile or runtime safely", (S,)),
    ("Pass Stage 5A regression suite", ("stage5a_regressions",)),
]


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args):
        super().__init__(*args)
        self.outcomes = {}

    def addSuccess(self, test):
        super().addSuccess(test)
        self.outcomes[test.id()] = "passed"

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.outcomes[test.id()] = "failed"

    def addError(self, test, error):
        super().addError(test, error)
        self.outcomes[test.id()] = "failed"

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.outcomes[test.id()] = "skipped"

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error:
            self.outcomes[test.id()] = "failed"


def evidence(outcomes, names):
    matched = {}
    for name in names:
        if name == "stage5a_regressions":
            group = {key: value for key, value in outcomes.items() if key.startswith("test_engine.")
                     or (key.startswith("test_http.") and ".test_stage5b_" not in key)}
            matched.update(group or {name: "blocked"})
        else:
            checks = {key: value for key, value in outcomes.items() if key.endswith("." + name)}
            matched.update(checks or {name: "blocked"})
    for status in ("failed", "blocked", "skipped"):
        if status in matched.values():
            return status, matched
    return "passed", matched


def main():
    stream = io.StringIO()
    started = time.monotonic()
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(stream=stream, resultclass=RecordedResult, verbosity=2).run(suite)
    elapsed = round(time.monotonic() - started, 3)
    print(stream.getvalue())
    folder = Path(__file__).parent
    acceptance = []
    for index, (requirement, tests) in enumerate(REQUIREMENTS, start=1):
        outcome, checks = evidence(result.outcomes, tests)
        acceptance.append({"requirement": f"AT-5B-{index:02d}", "outcome": outcome,
                           "check": requirement, "evidence": json.dumps(checks, sort_keys=True)})
    with (folder / "intelligence_integration_tests.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, acceptance[0].keys())
        writer.writeheader()
        writer.writerows(acceptance)
    (folder / "unittest.log").write_text(stream.getvalue(), encoding="utf-8")
    summary = {
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "platform": platform.system(),
        "elapsed_seconds": elapsed, "automated": {
            "executed": result.testsRun, "passed": list(result.outcomes.values()).count("passed"),
            "failed": list(result.outcomes.values()).count("failed"), "skipped": len(result.skipped), "blocked": 0,
        },
        "acceptance": {status: sum(row["outcome"] == status for row in acceptance)
                       for status in ("passed", "failed", "skipped", "blocked")},
        "tests": result.outcomes,
    }
    (folder / "test-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0 if result.wasSuccessful() and summary["acceptance"]["passed"] == len(REQUIREMENTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
