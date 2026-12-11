import concurrent.futures
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from backend.ussd import bank, model
from backend.ussd.engine import Engine, Problem

REFERENCE = Path(__file__).resolve().parents[1] / "backend" / "ussd" / "profiles" / "reference.json"
DEVICE = "local_test_handset_AAAAAAAAAAAAAA"
OTHER_DEVICE = "local_test_handset_BBBBBBBBBBBBBB"


class ManualClock:
    def __init__(self):
        self.value = 1_800_000_000_000

    def now(self):
        return self.value


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.engine = Engine(":memory:", model.Model.load_profile(REFERENCE), self.clock)
        self.addCleanup(self.engine.db.close)
        self.counter = 0

    def tick(self, elapsed):
        self.clock.value += elapsed
        self.engine.tick()

    def dial(self, launch="", device=DEVICE, language="en", dial_id=None):
        self.counter += 1
        return self.engine.dial(device, {
            "dial_id": dial_id or f"local_dial_reference_{self.counter:08d}", "launch": launch,
            "code": "*123#", "language": language,
        })

    def start(self, **spec):
        return self.dial(self.engine.invite(spec)["token"])

    def action(self, state, kind, **data):
        return self.engine.action(state["id"], DEVICE, kind, {"revision": state["revision"], **data})

    def complete_delay(self, state):
        latest = self.engine.records("operations", state["id"])[1][-1]
        if latest["completed_at"] is None:
            self.tick(int(latest["wait_ms"]))
        view = self.engine.state(state["id"], DEVICE)
        return self.action(view, "visible") if view["phase"] == "ready" else view

    def reply(self, state, value, **data):
        return self.complete_delay(self.action(state, "reply", value=value, **data))

    def transfer(self, state):
        state = self.complete_delay(state)
        for value in ("1", bank.RECIPIENTS[0], str(bank.TASK_AMOUNT), "1", bank.DUMMY_PIN):
            state = self.reply(state, value)
        return state

    def test_controlled_timeout_boundaries_and_visible_start(self):
        for timeout in (30, 45, 60):
            with self.subTest(timeout=timeout):
                for offset in (-1, 0, 1):
                    state = self.start(timeout=timeout, overall_ms=5, failure_rate=1, countdown=True)
                    self.tick(1499)
                    self.assertEqual(self.engine.state(state["id"], DEVICE)["phase"], "waiting")
                    self.tick(1)
                    self.tick(120_000)
                    view = self.engine.state(state["id"], DEVICE)
                    self.assertEqual(view["phase"], "ready")
                    self.assertNotIn("countdown", view)
                    view = self.action(view, "visible")
                    self.assertEqual(view["remaining_ms"], timeout * 1000)
                    self.clock.value += timeout * 1000 + offset
                    next_view = self.action(view, "reply", value="1")
                    self.assertEqual(next_view["phase"], "waiting" if offset < 0 else "closed")
                    if offset < 0:
                        self.action(next_view, "cancel")
                    else:
                        self.assertEqual(next_view["screen"], "expired")

    def test_success_has_five_prompts_and_idempotent_ledger(self):
        dial_id = "repeat_dial_reference_ABCDEFGHI"
        waiting = self.dial(dial_id=dial_id)
        self.assertEqual(waiting, self.dial(dial_id=dial_id))
        state = self.complete_delay(waiting)
        for screen, value in zip(bank.PROMPTS, ["1", bank.RECIPIENTS[0], "1500", "1", bank.DUMMY_PIN]):
            self.assertEqual(state["screen"], screen)
            self.tick(28_000)
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                replies = list(pool.map(lambda _: self.action(state, "reply", value=value), range(2)))
            self.assertEqual(replies[0], replies[1])
            state = self.complete_delay(replies[0])
        self.assertEqual(state["payment"]["status"], "success")
        detail = self.engine.detail(state["id"])
        self.assertEqual(len(detail["operations"]), 6)
        self.assertEqual({op["target_ms"] for op in detail["operations"]}, {1500})
        self.assertEqual({op["actual_ms"] for op in detail["operations"]}, {1500})
        balances = {row["account"]: row["balance"] for row in detail["accounts"]}
        self.assertEqual(balances["sender"], bank.BALANCE - 1500)
        self.assertEqual(balances[bank.RECIPIENTS[0]], 1500)
        self.assertEqual(sum(entry["delta"] for entry in detail["ledger"]), 0)
        self.assertEqual(len(detail["ledger"]), 2)
        self.assertNotIn(bank.DUMMY_PIN, [json.loads(event["data"]).get("value") for event in detail["events"]])

    def test_invalid_inputs_review_correction_and_pin_lock(self):
        state = self.complete_delay(self.start())
        for reply, screen, notice in (
            ("4", "main", "invalid_option"), ("1", "recipient", None),
            ("0781234567", "recipient", "invalid_recipient"), (bank.RECIPIENTS[0], "amount", None),
            ("-1", "amount", "invalid_amount"), ("0", "amount", "invalid_amount"),
            ("25001", "amount", "insufficient_balance"), ("1500", "review", None),
            ("2", "recipient", None), (bank.RECIPIENTS[1], "amount", None), ("500", "review", None),
            ("4", "review", "invalid_option"), ("1", "pin", None),
            ("8083", "pin", "invalid_pin"), ("8083", "pin", "invalid_pin"), ("8083", "pin_locked", None),
        ):
            state = self.reply(state, reply, corrections=2, browser_ms=122)
            self.assertEqual((state["screen"], state["notice"]), (screen, notice))
        detail = self.engine.detail(state["id"])
        self.assertEqual(detail["payments"], [])
        self.assertNotIn("8083", json.dumps([event["data"] for event in detail["events"]]))
        responses = [json.loads(event["data"]) for event in detail["events"] if event["kind"] == "reply_received"]
        self.assertTrue(all(row["corrections"] == 2 for row in responses))

    def test_invitation_owner_language_and_researcher_auth(self):
        invite = self.engine.invite({"language": "rw", "timeout": 45, "subject": "P08", "experience": "new"})
        state = self.dial(invite["token"])
        self.assertEqual(state["language"], "rw")
        with self.assertRaisesRegex(Problem, "session_missing"):
            self.engine.state(state["id"], OTHER_DEVICE)
        with self.assertRaisesRegex(Problem, "invite_unavailable"):
            self.dial(invite["token"], OTHER_DEVICE)
        token = self.engine.researcher_login()
        self.engine.researcher_auth(token)
        self.engine.researcher_logout(token)
        with self.assertRaisesRegex(Problem, "researcher_required"):
            self.engine.researcher_auth(token)

    def test_balanced_assignments_and_demographics_do_not_affect_timing(self):
        for _ in range(2):
            assignments = [
                self.engine.invite({"timeout": "balanced", "experience": experience})["config"]
                for experience in ("new", "occasional", "frequent")
            ]
            self.assertEqual(sorted(item["timeout_ms"] for item in assignments), [30_000, 45_000, 60_000])
            self.assertTrue(all(item["model"]["response_delay_ms"] == 1500 for item in assignments))

    def test_whole_reference_selection_and_evidence_based_replay(self):
        state = self.transfer(self.start(mode="realistic", profile="reference", seed=41))
        original = self.engine.detail(state["id"])
        trace = self.engine.model.start_session(41)
        self.assertEqual([op["target_ms"] for op in original["operations"]], trace)
        self.assertEqual(state["payment"]["status"], "success")
        replay = self.start(mode="diagnostic", replay_session=state["id"], countdown=True)
        self.assertTrue(replay["countdown"])
        result = self.transfer(replay)
        self.assertEqual(result["payment"]["status"], "success")
        self.assertEqual([op["target_ms"] for op in self.engine.detail(result["id"])["operations"]], trace)

    def test_trace_exhaustion_is_explicit(self):
        state = self.complete_delay(self.start(mode="realistic", profile="reference", seed=41))
        for _ in range(6):
            state = self.reply(state, "0")
        self.assertEqual(state["screen"], "connection_error")
        self.assertEqual(self.engine.detail(state["id"])["sessions"][0]["outcome"], "trace_exhausted")

    def test_gateway_application_and_overall_limits(self):
        state = self.complete_delay(self.start(mode="realistic", profile="reference", gateway_ms=200))
        self.assertEqual(state["screen"], "connection_error")
        operation = self.engine.detail(state["id"])["operations"][0]
        self.assertEqual((operation["result"], operation["actual_ms"]), ("gateway_limit", 200))
        state = self.complete_delay(self.start(mode="realistic", profile="reference", application_ms=100))
        state = self.reply(state, "1")
        self.assertEqual(self.engine.detail(state["id"])["operations"][-1]["result"], "application_limit")
        state = self.start(mode="realistic", profile="reference", overall_ms=150)
        self.tick(150)
        self.assertEqual(self.engine.state(state["id"], DEVICE)["screen"], "expired")
        self.assertEqual(self.engine.detail(state["id"])["sessions"][0]["outcome"], "overall_timeout")

    def test_unavailability_interruption_and_recovery_on_redial(self):
        state = self.complete_delay(self.start(mode="realistic", profile="unavailable", seed=41))
        self.assertEqual(state["screen"], "unavailable")
        invite = self.engine.invite({
            "mode": "realistic", "profile": "custom", "failure_rate": 1, "recovery_ms": 2000, "seed": 41,
        })
        failed = self.complete_delay(self.dial(invite["token"]))
        self.assertEqual(failed["screen"], "connection_error")
        self.assertEqual(self.engine.detail(failed["id"])["operations"][0]["fault"], "interrupted")
        self.tick(2000)
        recovered = self.complete_delay(self.dial(invite["token"]))
        self.assertEqual(recovered["screen"], "main")

    def test_cancellation_before_authorization_posts_nothing(self):
        state = self.complete_delay(self.start())
        for value in ("1", bank.RECIPIENTS[0], "1500", "1"):
            state = self.reply(state, value)
        state = self.action(state, "reply", value=bank.DUMMY_PIN)
        self.assertTrue(state["processing"])
        cancelled = self.action(state, "cancel")
        self.tick(5000)
        self.assertEqual(cancelled["screen"], "cancelled")
        self.assertEqual(self.engine.detail(state["id"])["payments"], [])

    def test_pending_success_survives_restart_then_reverses_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sessions.sqlite"
            self.engine = Engine(path, self.engine.model, self.clock)
            state = self.transfer(self.start(mode="diagnostic", profile="fixture", payment="pending_success",
                                             settlement_ms=600, reversal_ms=900))
            self.assertEqual(state["payment"]["status"], "pending")
            self.engine.db.close()
            self.engine = Engine(path, self.engine.model, self.clock)
            try:
                self.tick(600)
                self.assertEqual(self.engine.state(state["id"], DEVICE)["payment"]["status"], "success")
                self.tick(900)
                self.tick(1000)
                self.assertEqual(self.engine.state(state["id"], DEVICE)["payment"]["status"], "reversed")
                result = self.engine.detail(state["id"])
                self.assertEqual(len(result["ledger"]), 4)
                balances = {row["account"]: row["balance"] for row in result["accounts"]}
                self.assertEqual(balances["sender"], bank.BALANCE)
                self.assertEqual(balances[bank.RECIPIENTS[0]], 0)
            finally:
                self.engine.db.close()

    def test_pending_and_immediate_failures_do_not_debit(self):
        for scenario in ("failed", "pending_failed"):
            view = self.transfer(self.start(mode="diagnostic", profile="fixture", payment=scenario, settlement_ms=100))
            self.tick(100)
            self.assertEqual(self.engine.state(view["id"], DEVICE)["payment"]["status"], "failed")
            self.assertEqual(self.engine.detail(view["id"])["ledger"], [])

    def test_unattended_drill_logs_remaining_and_end(self):
        state = self.complete_delay(self.start(purpose="drill", timeout=45))
        self.tick(10_000)
        self.engine.exposure(state["id"], "start")
        self.tick(35_020)
        detail = self.engine.detail(state["id"])
        markers = [json.loads(event["data"]) for event in detail["events"] if event["kind"].startswith("unattended_")]
        self.assertEqual(markers, [{"pin_required": True, "remaining_ms": 35_000},
                                   {"duration_ms": 35_000, "reason": "user_timeout"}])
        self.assertEqual(detail["sessions"][0]["outcome"], "user_timeout")
        self.assertEqual(self.engine.dashboard()["counts"], [])


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(REFERENCE.read_text(encoding="utf-8"))

    def test_nested_zip_and_checksum(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("nested/stage4_validation/ussd_runtime_profile.json", REFERENCE.read_bytes())
                archive.writestr("nested/stage4_validation/ussd_latency_runtime.py", "raise RuntimeError()")
            loaded = model.Model.load_profile(path)
            self.assertEqual(loaded.metadata["checksum_sha256"], model.Model.load_profile(REFERENCE).metadata["checksum_sha256"])

    def test_rejects_invalid_values_and_units(self):
        for bad in (True, None, -1, "640 ms", float("inf"), float("nan")):
            with self.subTest(bad=bad):
                self.data["traces_ms"][0][0] = bad
                with self.assertRaises(ValueError):
                    model.Model(self.data, "test")
        self.data["traces_ms"][0][0] = 640
        self.data["units"] = "s"
        with self.assertRaisesRegex(ValueError, "units ms"):
            model.Model(self.data, "test")

    def test_parametric_and_empirical_adapters_are_seeded(self):
        candidate = {"empirical": {"samples_ms": [420, 640, 750]},
                     "lognormal": {"shape": 0.16, "scale_ms": 530},
                     "gamma": {"shape": 37.4, "scale_ms": 14.5}}
        for kind, params in candidate.items():
            self.data["model_type"] = kind
            self.data["distributions"] = {
                name: {"kind": kind, **params} for name in ("session_establishment", "menu_response")
            }
            runtime = model.Model(self.data, "test")
            self.assertEqual(len(runtime.start_session(14)), 6)
            self.assertEqual(runtime.start_session(14), runtime.start_session(14))
            self.assertNotEqual(runtime.start_session(14), runtime.start_session(251))
