import concurrent.futures
import json
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.ussd import bank, intelligence as intel
from backend.ussd.engine import Engine
from backend.ussd.model import Model
from backend.ussd.store import SCHEMA
from backend.ussd.telemetry import EXPORTS, latency, summarize

DEVICE = "stage5b_validation_handset_00001"
ROTATION = [[0, 1, 0], [0, 0, 1], [1, 0, 0]]


class Clock:
    def __init__(self):
        self.value = 1_800_000_000_000

    def now(self):
        return self.value


class Stage5BTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.reference = Model.load_profile(intel.REFERENCE)
        self.engine = Engine(":memory:", self.reference, self.clock)
        self.addCleanup(self.engine.db.close)
        self.counter = 0

    def invite(self, preset="automatic", network=None, **kwargs):
        spec = {"mode": "realistic", "purpose": "developer_test", **kwargs}
        if spec["mode"] != "controlled":
            spec["profile"] = "intelligent"
            spec["intelligence"] = {"preset": preset, **(network or {})}
        return self.engine.invite(spec)

    def dial(self, invite, device=DEVICE, dial_id=None):
        self.counter += 1
        return self.engine.dial(device, {"code": "*123#", "launch": invite["token"],
                                         "dial_id": dial_id or f"stage5b_dial_request_{self.counter:08d}"})

    def act(self, state, action, device=DEVICE, **spec):
        return self.engine.action(state["id"], device, action, {"revision": state["revision"], **spec})

    def latest(self, state):
        return self.engine.detail(state["id"])["operations"][-1]

    def wait(self, state, device=DEVICE, extra=0):
        self.clock.value += int(self.latest(state)["wait_ms"]) + extra
        self.engine.tick()
        return self.engine.state(state["id"], device)

    def prompt(self, state):
        state = self.wait(state)
        self.assertEqual(state["phase"], "ready")
        return self.act(state, "visible")

    def rows(self, name):
        return self.engine.records(name)[1]

    def plans(self, state):
        return list(self.engine.network.recorded(state["id"]).values())

    def test_artifact_lineage_and_model_evidence(self):
        source = intel.REFERENCE.read_bytes()
        bundled = intel.PROFILE.read_bytes()
        expected = "68e22759190ff049d22fef94b7186b61fd9681c4595947f3d256a116a20b058e"
        self.assertTrue(isinstance(self.engine.network.adapter.prototype, intel.NetworkEnvironment))
        self.assertEqual(self.engine.network.active(), expected)
        self.assertEqual(intel.sha(bundled), expected)
        profile = intel.profile(bundled)
        self.assertEqual(profile["source_profile_sha256"], intel.sha(source))
        self.assertEqual(profile["traces_ms"], json.loads(source)["traces_ms"])
        archive = intel.ARTIFACTS / "stage1_4" / "USSD_Stages1_4_Results.zip"
        with zipfile.ZipFile(archive) as original:
            for member in ("ussd_runtime_profile.json", "ussd_latency_runtime.py", "validation_report.json",
                           "ussd_infrastructure_model.json"):
                name = next(entry for entry in original.namelist() if entry.endswith("/" + member))
                self.assertEqual(original.read(name), (archive.parent / member).read_bytes())
        with zipfile.ZipFile(intel.STAGE4C / "USSD_Stage4C_Intelligence_Results (1).zip") as original:
            for member in ("intelligence_runtime.py", "intelligence_profile.json"):
                self.assertEqual(original.read("stage4c_intelligence/" + member), (intel.STAGE4C / member).read_bytes())
        meta = self.engine.intelligence_dashboard()["models"]["active_metadata"]
        self.assertEqual((meta["reference_sample_count"], meta["independent_validation"]), (5, "not_performed"))
        scores = {(row["task"], row["model"]): round(float(row["roc_auc"]), 3) for row in meta["evaluation"]}
        self.assertEqual(scores["label", "portable_logistic"], .886)
        self.assertEqual(scores["label", "gradient_boosting_challenger"], .898)
        self.assertEqual(scores["multiple_session_terminations", "portable_logistic"], .779)
        self.assertEqual(scores["multiple_session_terminations", "gradient_boosting_challenger"], .795)

    def test_profile_validation_and_model_replacement(self):
        for bad in (-1, True, "600", float("inf"), float("nan")):
            data = json.loads(intel.PROFILE.read_bytes())
            data["traces_ms"][0][0] = bad
            with self.assertRaises(ValueError):
                intel.validate(data)
        for invalid in ([[.9, .1, .1]] * 3, [[1, -1, 1]] * 3, [[1, 0]] * 3):
            with self.assertRaises(ValueError):
                self.invite(network={"matrix": invalid})
        with self.assertRaises(ValueError):
            self.invite("custom", network={"multiplier": -1})
        with self.assertRaises(ValueError):
            self.invite("custom", network={"forced_state": "severe"})
        with self.assertRaises(ValueError):
            self.invite(gateway_ms=1.5)
        data = json.loads(intel.PROFILE.read_bytes())
        data["synthetic_models"]["label"]["features"] = ["guessed"]
        with self.assertRaises(ValueError):
            self.engine.import_intelligence(json.dumps(data))
        before = self.invite("stable")
        changed = json.loads(intel.PROFILE.read_bytes())
        changed["ewma_alpha"] = .4
        after = self.engine.import_intelligence(json.dumps(changed))
        self.assertNotEqual(after["checksum"], before["config"]["intelligence_model"])
        self.assertEqual(after["evaluation"], [])
        self.assertEqual(self.invite()["config"]["intelligence_model"], after["checksum"])
        first = self.dial(before)
        self.assertEqual(self.rows("infrastructure_requests")[-1]["model_version"], before["config"]["intelligence_model"])
        self.assertEqual(first["phase"], "waiting")

    def test_forced_states_and_deterministic_targets(self):
        results = []
        for preset, state, multiplier in (("stable", "normal", 1), ("degraded", "degraded", 2), ("severe", "severe", 4)):
            first = self.dial(self.invite(preset, mode="diagnostic", seed=21, network={"environment": "run_a"}))
            second = self.dial(self.invite(preset, mode="diagnostic", seed=21, network={"environment": "run_b"}))
            [plan_a], [plan_b] = self.plans(first), self.plans(second)
            self.assertEqual(plan_a, plan_b)
            self.assertEqual(plan_a["scenario"], state)
            results.append(plan_a["target_delay_ms"] / multiplier)
        self.assertEqual(len(set(results)), 1)
        self.assertIn(results[0], [trace[0] for trace in self.reference.traces])
        forced = self.dial(self.invite(mode="diagnostic", network={"forced_state": "severe"}))
        self.assertEqual(self.plans(forced)[0]["scenario"], "severe")

    def test_persistent_markov_transitions_and_restart(self):
        settings = {"matrix": ROTATION, "environment": "restart"}
        with tempfile.TemporaryDirectory() as path:
            database = Path(path) / "study.sqlite3"
            self.engine = Engine(database, self.reference, self.clock)
            invite = self.invite(network=settings, seed=18)
            first = self.dial(invite)
            self.assertEqual(self.plans(first)[0]["scenario"], "degraded")
            self.engine.db.close()
            self.engine = Engine(database, self.reference, self.clock)
            try:
                output = self.wait(first)
                self.assertEqual(output["phase"], "ready")
                reply = self.act(self.act(output, "visible"), "reply", value="1")
                self.assertEqual(self.plans(reply)[-1]["scenario"], "degraded")
                second = self.dial(self.invite(network=settings, seed=18))
                third = self.dial(self.invite(network=settings, seed=18))
                self.assertEqual([self.plans(state)[0]["scenario"] for state in (second, third)], ["severe", "normal"])
                env = self.engine.intelligence_dashboard()["environment"]
                self.assertEqual((env["session_count"], env["request_count"]), (3, 4))
                self.assertEqual([row["network_state"] for row in self.rows("network_state_history")],
                                 ["degraded", "severe", "normal"])
                comparison = [self.dial(self.invite(network={**settings, "environment": "control"}, seed=18))
                              for _ in range(3)]
                self.assertEqual([self.plans(state)[0] for state in comparison],
                                 [self.plans(state)[0] for state in (first, second, third)])
            finally:
                self.engine.db.close()

    def test_temporary_interruption_recovery_and_interruption_cadence(self):
        invite = self.invite("temporary")
        interrupted = self.wait(self.dial(invite))
        self.assertEqual(interrupted["screen"], "connection_error")
        self.assertEqual(self.rows("intelligence_observations")[-1]["result"], "interrupted")
        ready = self.wait(self.dial(invite))
        self.assertEqual(ready["phase"], "ready")
        history = self.rows("network_state_history")
        self.assertEqual(history[-1]["network_state"], "normal")
        self.assertEqual(history[-1]["recovered"], 1)
        cadence = self.invite("intermittent", seed=43)
        labels = []
        for _ in range(5):
            state = self.dial(cadence)
            labels.append(self.plans(state)[0]["scripted_interruption"])
            self.act(state, "cancel")
        self.assertEqual(labels, [False, False, False, False, True])

    def test_within_session_script_and_recorded_replay(self):
        first = self.dial(self.invite("recovery"))
        state = self.prompt(first)
        for value in ("1", bank.RECIPIENTS[0], "1500", "1", bank.DUMMY_PIN):
            state = self.act(state, "reply", value=value)
            state = self.wait(state)
            if state["phase"] == "ready":
                state = self.act(state, "visible")
        self.assertEqual(state["payment"]["status"], "success")
        plans = self.plans(state)
        self.assertEqual([plan["scenario"] for plan in plans], ["severe", "severe", "degraded", "normal", "normal", "normal"])
        replay = self.engine.invite({"mode": "diagnostic", "replay_session": first["id"], "countdown": True})
        state = self.prompt(self.dial(replay))
        self.assertTrue(state["countdown"])
        for value in ("1", bank.RECIPIENTS[0], "1500", "1", bank.DUMMY_PIN):
            state = self.wait(self.act(state, "reply", value=value))
            if state["phase"] == "ready":
                state = self.act(state, "visible")
        self.assertEqual(self.plans(state), plans)
        self.assertNotEqual(replay["config"]["environment_id"], self.rows("infrastructure_requests")[0]["environment_id"])

    def test_within_session_markov_extension_and_gradual_preset(self):
        config = self.invite(network={"matrix": ROTATION, "transition_policy": "request"}, seed=26)
        state = self.prompt(self.dial(config))
        state = self.act(state, "reply", value="1")
        self.assertEqual([p["scenario"] for p in self.plans(state)], ["degraded", "severe"])
        gradual = self.prompt(self.dial(self.invite("gradual")))
        for value in ("1", bank.RECIPIENTS[0], "1500", "1"):
            gradual = self.prompt(self.act(gradual, "reply", value=value))
        self.assertEqual([p["scenario"] for p in self.plans(gradual)], ["normal", "normal", "degraded", "degraded", "severe"])

    def test_infrastructure_risk_and_early_deadlines(self):
        state = self.dial(self.invite("connection_deadline"))
        initial = self.latest(state)
        self.assertGreater(initial["target_ms"], initial["wait_ms"])
        self.assertEqual(initial["wait_ms"], 700)
        self.assertEqual(self.wait(state)["screen"], "connection_error")
        result = self.rows("intelligence_observations")[-1]
        self.assertEqual((result["result"], result["actual_delay_ms"]), ("connection_deadline", 700))
        self.assertEqual((result["session_termination_risk"], result["termination_risk_scope"]),
                         (1, "conditional_per_request"))
        self.assertEqual(result["deadline_miss_expected"], 1)
        self.assertIsNone(result["response_delay_anomaly_score"])
        self.assertEqual([row["kind"] for row in self.rows("infrastructure_deadline_events")], ["assessment", "outcome"])
        state = self.prompt(self.dial(self.invite("application_deadline")))
        self.wait(self.act(state, "reply", value="1"))
        self.assertEqual(self.rows("intelligence_observations")[-1]["result"], "application_deadline")
        state = self.dial(self.invite("stable", overall_ms=45))
        self.clock.value += 45
        self.engine.tick()
        self.assertEqual(self.engine.state(state["id"], DEVICE)["screen"], "expired")
        self.assertEqual(self.rows("intelligence_observations")[-1]["result"], "overall_timeout")

    def test_unexpected_deadline_and_scheduling_overhead(self):
        basic = self.dial(self.invite("stable", seed=42))
        target = self.latest(basic)["target_ms"]
        self.act(basic, "cancel")
        state = self.dial(self.invite("stable", seed=42, gateway_ms=int(target) + 150,
                                      network={"environment": "timeout_case"}))
        self.wait(state, extra=150)
        result = self.rows("intelligence_observations")[-1]
        self.assertEqual((result["deadline_miss_expected"], result["actual_deadline_missed"]), (0, 1))
        self.assertEqual(result["session_termination_risk"], .001)
        self.assertEqual(result["timing_error_ms"], 150)
        self.assertIn("scheduling_overhead", [row["kind"] for row in self.rows("infrastructure_alerts")])

    def test_live_anomaly_degradation_and_alert_deduplication(self):
        state = self.prompt(self.dial(self.invite("degraded")))
        for value in ("1", bank.RECIPIENTS[0], "1500"):
            state = self.prompt(self.act(state, "reply", value=value))
        results = self.rows("intelligence_observations")
        self.assertEqual(len(results), 4)
        for row in results:
            ratio = row["actual_delay_ms"] / row["reference_latency_ms"]
            self.assertEqual(row["response_delay_anomaly_score"], intel.severity(ratio))
            self.assertAlmostEqual(row["relative_latency_deviation"], ratio - 1)
        self.assertTrue(any(row["classification"] == "sustained_degradation" for row in results))
        elevated = [row for row in self.rows("infrastructure_alerts") if row["kind"] == "elevated_response_delay"]
        self.assertEqual(len(elevated), 1)
        self.assertGreater(elevated[0]["occurrences"], 1)
        self.assertTrue(any(row["kind"] == "sustained_degradation" for row in self.rows("infrastructure_alerts")))

    def test_synthetic_feature_abstention_and_advisory_use(self):
        self.prompt(self.dial(self.invite("stable")))
        [live] = self.rows("security_intelligence_results")
        self.assertEqual(live["status"], "insufficient_features")
        self.assertEqual(json.loads(live["scores"]), {})
        self.assertEqual(json.loads(live["feature_availability"])["signal_strength_anomaly"], "unavailable_radio")
        with self.assertRaises(ValueError):
            self.engine.synthetic_diagnostic({"delay_ms": 2500, "signal": 1, "unexpected": 0})
        with self.assertRaises(ValueError):
            self.engine.synthetic_diagnostic({"source": "synthetic_fixture", "delay_ms": 2500, "signal": 1})
        fixture = self.engine.synthetic_diagnostic({"source": "synthetic_fixture", "delay_ms": 2500,
                                                   "signal": 1, "unexpected": 0})
        self.assertTrue(fixture["advisory"])
        self.assertEqual(set(fixture["scores"]), set(intel.TARGETS))
        self.assertEqual(set(fixture["contributions"]["label"]), set(intel.FEATURES) | {"intercept"})
        outside = self.engine.synthetic_diagnostic({"source": "synthetic_fixture", "delay_ms": 31000,
                                                    "signal": 0, "unexpected": 0})
        self.assertEqual(outside["status"], "outside_training_range_or_gate")
        meta = self.engine.intelligence_dashboard()["models"]["active_metadata"]
        self.assertFalse(meta["repeated_termination_operational_use"])
        self.assertFalse(meta["bank_timeout_operational_use"])

    def test_operations_idempotency_and_late_or_stale_actions(self):
        invite = self.invite("stable", timeout=30)
        identifier = "unique_5b_receipt_2026001"
        base = self.dial(invite, dial_id=identifier)
        repeated = self.dial(invite, dial_id=identifier)
        self.assertEqual(base, repeated)
        prompt = self.prompt(base)
        sent = self.act(prompt, "reply", value="1")
        self.assertEqual(self.act(prompt, "reply", value="1"), sent)
        ready = self.prompt(sent)
        self.clock.value += 30_000
        late = self.act(ready, "reply", value=bank.RECIPIENTS[0])
        self.assertEqual(late["screen"], "expired")
        self.assertEqual(len(self.rows("infrastructure_requests")), 2)
        self.assertEqual(len(self.rows("intelligence_observations")), 2)

    def test_shared_network_concurrent_isolated_sessions(self):
        invitations = [self.invite("stable", subject=f"qa_{index}") for index in range(12)]

        def start(index):
            device = f"concurrency_device_{index:08d}"
            return self.engine.dial(device, {"code": "*123#", "launch": invitations[index]["token"],
                                             "dial_id": f"concurrent_dial_{index:08d}"})

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            states = list(pool.map(start, range(len(invitations))))
        self.assertEqual(len({state["id"] for state in states}), 12)
        rows = self.rows("infrastructure_requests")
        self.assertEqual(len({row["environment_id"] for row in rows}), 1)
        self.assertEqual({row["session_sequence"] for row in rows}, set(range(1, 13)))
        self.clock.value += 2000
        self.engine.tick()
        for index, state in enumerate(states):
            view = self.engine.state(state["id"], f"concurrency_device_{index:08d}")
            self.assertEqual(view["phase"], "ready")
            self.assertEqual(self.engine.detail(state["id"])["sessions"][0]["subject"], f"qa_{index}")

    def test_controlled_protocol_and_formal_record_isolation(self):
        for timeout in (30, 45, 60):
            invite = self.engine.invite({"mode": "controlled", "timeout": timeout, "experience": "frequent",
                                         "countdown": True, "overall_ms": 100, "payment": "failed",
                                         "intelligence": {"preset": "severe"}, "failure_rate": 1})
            state = self.dial(invite)
            self.assertEqual((self.latest(state)["target_ms"], self.latest(state)["fault"]), (1500, None))
            self.assertEqual(invite["config"]["payment"], "success")
            ready = self.prompt(state)
            self.assertNotIn("countdown", ready)
            self.assertEqual(ready["remaining_ms"], timeout * 1000)
            self.clock.value += 500
            waiting = self.act(ready, "reply", value="1")
            self.act(waiting, "cancel")
            responses = [json.loads(row["data"]) for row in self.engine.detail(state["id"])["events"]
                         if row["kind"] == "reply_received"]
            self.assertEqual(responses[0]["response_ms"], 500)
        for purpose in ("pilot", "developer_test", "demonstration", "drill"):
            self.act(self.dial(self.invite(mode="controlled", purpose=purpose)), "cancel")
        self.act(self.dial(self.invite("stable")), "cancel")
        self.assertEqual(sum(row["started"] for row in self.engine.dashboard()["counts"]), 3)
        self.assertEqual(len(self.rows("infrastructure_requests")), 1)

    def test_intelligent_authorization_settles_after_session_disconnect(self):
        state = self.prompt(self.dial(self.invite("stable", payment="pending_success", settlement_ms=500)))
        for value in ("1", bank.RECIPIENTS[0], "1500", "1"):
            state = self.prompt(self.act(state, "reply", value=value))
        incorrect = self.prompt(self.act(state, "reply", value="8083"))
        self.assertEqual(incorrect["notice"], "invalid_pin")
        self.assertEqual(self.engine.detail(state["id"])["payments"], [])
        final = self.act(incorrect, "reply", value=bank.DUMMY_PIN)
        self.assertEqual(self.act(incorrect, "reply", value=bank.DUMMY_PIN), final)
        self.assertEqual(self.engine.detail(final["id"])["payments"][0]["status"], "authorized")
        stopped = self.act(final, "cancel")
        self.assertEqual(stopped["screen"], "transfer_disconnected")
        self.clock.value += 3000
        self.engine.tick()
        self.assertEqual(self.engine.detail(final["id"])["payments"][0]["status"], "pending")
        self.clock.value += 500
        self.engine.tick()
        result = self.engine.detail(final["id"])
        self.assertEqual(result["sessions"][0]["outcome"], "cancelled")
        self.assertEqual(len(result["payments"]), 1)
        self.assertEqual(result["payments"][0]["status"], "success")
        self.assertEqual(len(result["ledger"]), 2)
        self.assertNotIn("8083", json.dumps([row["data"] for row in result["events"]]))
        self.assertTrue(all("value" not in json.loads(row["data"]) for row in result["events"]))
        researcher = self.engine.researcher_login()
        self.assertNotEqual(self.engine.db.execute("SELECT token_hash FROM researchers").fetchone()[0], researcher)
        self.assertNotIn(researcher, json.dumps(self.rows("events")))

    def test_missing_stage4c_profile_leaves_controlled_available(self):
        with tempfile.TemporaryDirectory() as path, patch.object(intel, "PROFILE", Path("missing-stage4c.json")):
            with closing(sqlite3.connect(Path(path) / "legacy.sqlite3")) as db, db:
                db.executescript(SCHEMA)
                self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='model_versions'").fetchone())
                db.execute("INSERT INTO assignments VALUES (1,45)")
                db.execute("""INSERT INTO sessions (id,owner,dial_id,subject,experience,purpose,language,config,
                           trace,started_at,recovery_anchor,phase,screen) VALUES ('legacy-id','hash','legacy-dial','legacy-code',
                           'unknown','study','en','{"timeout_ms":45000}','[]',1,1,'closed','cancelled')""")
                db.execute("""INSERT INTO events(session_id,at,kind,screen,revision,data)
                           VALUES ('legacy-id',1,'session_ended','cancelled',1,'{}')""")
            self.engine = Engine(Path(path) / "legacy.sqlite3", self.reference, self.clock)
            try:
                self.assertFalse(self.engine.intelligence_dashboard()["models"]["available"])
                with self.assertRaisesRegex(ValueError, "model is unavailable"):
                    self.invite()
                state = self.dial(self.invite(mode="controlled"))
                self.assertEqual(self.latest(state)["target_ms"], 1500)
                self.assertIn("model_unavailable", [row["kind"] for row in self.rows("infrastructure_alerts")])
                self.assertEqual(self.engine.db.execute("SELECT timeout FROM assignments").fetchone()[0], 45)
                self.assertEqual(self.rows("sessions")[0]["subject"], "legacy-code")
                self.assertEqual(self.rows("events")[0]["session_id"], "legacy-id")
            finally:
                self.engine.db.close()
        with tempfile.TemporaryDirectory() as path:
            database = Path(path) / "runtime.sqlite3"
            self.engine = Engine(database, self.reference, self.clock)
            state = self.dial(self.invite("stable"))
            self.engine.db.close()
            with patch.object(intel, "NetworkEnvironment", None):
                self.engine = Engine(database, self.reference, self.clock)
                try:
                    self.assertFalse(self.engine.intelligence_dashboard()["models"]["available"])
                    self.assertEqual(self.wait(state)["phase"], "ready")
                    self.assertEqual(self.rows("intelligence_observations")[-1]["classification"], "runtime_unavailable")
                    with self.assertRaisesRegex(ValueError, "runtime is unavailable"):
                        self.invite()
                    study = self.dial(self.invite(mode="controlled"))
                    self.assertEqual(self.latest(study)["target_ms"], 1500)
                finally:
                    self.engine.db.close()

    def test_runtime_exports_and_empty_denominators(self):
        self.assertIsNone(summarize([])["success_rate"])
        self.assertIsNone(latency(list(range(9)))["p90_ms"])
        self.assertIsNotNone(latency(list(range(20)))["p95_ms"])
        state = self.prompt(self.dial(self.invite("stable", subject="test_export")))
        self.act(state, "cancel")
        for name in (*EXPORTS, "sessions", "events", "operations", "payments", "ledger"):
            with self.subTest(name=name):
                header, rows = self.engine.records(name)
                self.assertTrue(header)
                self.assertTrue(all(set(row) == set(header) for row in rows))
        observations = self.rows("intelligence_observations")
        self.assertTrue(observations[0]["event_timestamp_utc"].endswith("Z"))
        self.assertEqual(observations[0]["participant_id"], "test_export")
        self.assertTrue(observations[0]["trial_id"])
        snapshot = self.engine.intelligence_dashboard()
        self.assertEqual(snapshot["requests"][0]["result"], "delivered")
        self.assertEqual(snapshot["performance"]["establishment"]["responses_delivered"], 1)
