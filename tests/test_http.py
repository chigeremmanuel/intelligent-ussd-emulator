import csv
from concurrent.futures import ThreadPoolExecutor
import io
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

from backend.ussd import bank
from backend.ussd.__main__ import Handler, scheduler
from backend.ussd.engine import Engine
from backend.ussd.intelligence import PROFILE, sha
from backend.ussd.model import Model

REFERENCE = Path(__file__).resolve().parents[1] / "backend" / "ussd" / "profiles" / "reference.json"


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.engine = Engine(":memory:", Model.load_profile(REFERENCE))
        cls.server.password = b"disposable-test-password"
        cls.stop = threading.Event()
        cls.worker = threading.Thread(target=scheduler, args=(cls.server.engine, cls.stop), daemon=True)
        cls.http = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.worker.start()
        cls.http.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.http.join()
        cls.server.server_close()
        cls.stop.set()
        cls.worker.join()
        cls.server.engine.db.close()

    def request(self, endpoint, body=None, token=None, origin=None, as_bytes=False, device=None):
        headers = {"X-USSD-Device": device or "http_test_device_QWERTYUIOP1234"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if origin:
            headers["Origin"] = origin
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        request = urllib.request.Request(self.url + endpoint, data=body, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            content = response.read()
            return content if as_bytes else content.decode("utf-8")

    def api(self, endpoint, body=None, token=None, device=None):
        return json.loads(self.request(endpoint, body, token, device=device))

    def researcher(self):
        return self.api("/api/researcher/login", {"password": self.server.password.decode()})["token"]

    def wait(self, state, after, device=None):
        deadline = time.monotonic() + 8
        endpoint = f'/api/session/{state["id"]}'
        while state["phase"] == "waiting" and time.monotonic() < deadline:
            time.sleep(0.025)
            state = self.api(endpoint, device=device)
        self.assertNotEqual(state["phase"], "waiting")
        return state, (time.monotonic() - after) * 1000

    def test_frontend_assets_and_backend_boundary(self):
        frontend = Path(__file__).resolve().parents[1] / "frontend"
        mappings = {
            "/": "pages/index.html", "/live": "pages/index.html",
            "/researcher": "pages/researcher.html",
            "/static/handset.js": "scripts/handset.js",
            "/static/researcher.js": "scripts/researcher.js",
            "/static/intelligence-console.js": "scripts/intelligence-console.js",
            "/static/style.css": "styles/style.css",
            "/static/en.json": "locales/en.json", "/static/rw.json": "locales/rw.json",
        }
        for url, relative in mappings.items():
            with self.subTest(url=url):
                self.assertEqual(self.request(url, as_bytes=True), (frontend / relative).read_bytes())
        for url in ("/backend/ussd/engine.py", "/static/engine.py",
                    "/static/intelligence_profile.json", "/static/unknown.js",
                    "/static/../backend/ussd/engine.py", "/data/ussd.sqlite3"):
            with self.subTest(url=url):
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    self.request(url)
                self.assertEqual(denied.exception.code, 404)
                denied.exception.close()

    def test_researcher_access_and_origin(self):
        self.assertIn("USSD research simulator", self.request("/"))
        self.assertIn("Research console", self.request("/researcher"))
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.api("/api/researcher/dashboard")
        self.addCleanup(missing.exception.close)
        self.assertEqual(missing.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as cross_origin:
            self.request("/api/dial", {}, origin="https://other.invalid")
        self.addCleanup(cross_origin.exception.close)
        self.assertEqual(cross_origin.exception.code, 403)

    def test_controlled_transfer_waits_for_every_operation_and_exports(self):
        token = self.researcher()
        invite = self.api("/api/researcher/invite", {"timeout": 60, "subject": "http-qa"}, token)
        started = time.monotonic()
        state = self.api("/api/dial", {"dial_id": "http_full_transfer_0000000001",
                                     "code": "*123#", "launch": invite["token"]})
        self.assertEqual(state["phase"], "waiting")
        endpoint = f'/api/session/{state["id"]}'
        for expected, reply in zip(bank.PROMPTS, ("1", bank.RECIPIENTS[0], "1500", "1", bank.DUMMY_PIN)):
            state, elapsed = self.wait(state, started)
            self.assertGreaterEqual(elapsed, 1495)
            self.assertEqual((state["phase"], state["screen"]), ("ready", expected))
            self.assertNotIn("remaining_ms", state)
            state = self.api(endpoint + "/visible", {"revision": state["revision"]})
            self.assertEqual(state["remaining_ms"], 60_000)
            self.assertNotIn("countdown", state)
            started = time.monotonic()
            state = self.api(endpoint + "/reply", {"revision": state["revision"], "value": reply})
        state, elapsed = self.wait(state, started)
        self.assertGreaterEqual(elapsed, 1495)
        self.assertEqual(state["payment"]["status"], "success")
        exported = list(csv.DictReader(self.request("/api/researcher/export/operations.csv", token=token).splitlines()))
        operations = [operation for operation in exported if operation["session_id"] == state["id"]]
        self.assertEqual(len(operations), 6)
        self.assertTrue(all(float(operation["target_ms"]) == 1500 for operation in operations))
        self.assertTrue(all(float(operation["actual_ms"]) >= 1500 for operation in operations))

    def test_realistic_scheduler_applies_reference_latency(self):
        token = self.researcher()
        invite = self.api("/api/researcher/invite", {"mode": "realistic", "profile": "reference", "seed": 41}, token)
        started = time.monotonic()
        state = self.api("/api/dial", {"dial_id": "http_realistic_trace_00000001",
                                     "code": "*123#", "launch": invite["token"]})
        state, elapsed = self.wait(state, started)
        detail = self.api(f'/api/researcher/session/{state["id"]}', token=token)
        [operation] = detail["operations"]
        target = self.server.engine.model.start_session(41)[0]
        self.assertEqual(operation["target_ms"], target)
        self.assertGreaterEqual(operation["actual_ms"], target)
        self.assertGreaterEqual(elapsed, target - 5)

    def test_stage5b_real_time_plan_and_live_monitoring(self):
        token = self.researcher()
        invite = self.api("/api/researcher/invite", {"mode": "realistic", "seed": 42, "purpose": "developer_test",
                          "intelligence": {"preset": "stable", "environment": "live_http"}}, token)
        environment = invite["config"]["environment_id"]
        query = f"/api/researcher/intelligence?environment={environment}"
        started = time.monotonic()
        state = self.api("/api/dial", {"dial_id": "intelligent_live_http_000001",
                                     "code": "*123#", "launch": invite["token"]})
        before = self.api(query, token=token)
        [plan] = before["requests"]
        self.assertEqual(state["phase"], "waiting")
        self.assertEqual(plan["session_id"], state["id"])
        self.assertIsNone(plan["actual_delay_ms"])
        self.assertIsNone(before["performance"]["all"]["success_rate"])
        state, elapsed = self.wait(state, started)
        after = self.api(query, token=token)
        [result] = after["requests"]
        self.assertEqual(state["phase"], "ready")
        self.assertEqual(result["target_delay_ms"], plan["target_delay_ms"])
        self.assertGreaterEqual(result["actual_delay_ms"], plan["target_delay_ms"])
        self.assertGreaterEqual(elapsed, plan["target_delay_ms"] - 5)
        self.assertLess(elapsed, plan["target_delay_ms"] + 900)
        self.assertGreaterEqual(result["response_delay_anomaly_score"], 0)
        self.assertEqual(after["performance"]["all"]["responses_delivered"], 1)
        self.assertEqual(after["network_state_history"][0]["network_state"], "normal")
        deadline = self.api("/api/researcher/invite", {"mode": "realistic", "purpose": "developer_test",
                            "intelligence": {"preset": "connection_deadline", "environment": "live_http"}}, token)
        started = time.monotonic()
        blocked = self.api("/api/dial", {"dial_id": "intelligent_live_http_000002",
                                       "code": "*123#", "launch": deadline["token"]})
        blocked, elapsed = self.wait(blocked, started)
        self.assertEqual(blocked["screen"], "connection_error")
        self.assertGreaterEqual(elapsed, 695)
        self.assertLess(elapsed, 1600)

    def test_stage5b_authorized_diagnostics_and_export_bundle(self):
        token = self.researcher()
        for endpoint in ("/api/researcher/intelligence", "/api/researcher/export/consolidated.zip",
                         "/api/researcher/intelligence/performance"):
            with self.assertRaises(urllib.error.HTTPError) as denied:
                self.api(endpoint)
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as denied:
            self.api("/api/researcher/intelligence/import", {"profile_json": "{}"})
        self.assertEqual(denied.exception.code, 403)
        denied.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as invalid:
            self.api("/api/researcher/intelligence/import", {"profile_json": "{}"}, token)
        self.assertEqual(invalid.exception.code, 400)
        invalid.exception.close()
        valid = self.api("/api/researcher/intelligence/import",
                         {"profile_json": PROFILE.read_bytes().decode("utf-8")}, token)
        self.assertEqual(valid["checksum"], sha(PROFILE.read_bytes()))
        self.assertEqual(self.api("/api/researcher/intelligence/models", token=token)["active"], valid["checksum"])
        scores = self.api("/api/researcher/intelligence/synthetic", {"source": "synthetic_fixture", "delay_ms": 2500,
                          "signal": 1, "unexpected": 0}, token)
        self.assertTrue(scores["advisory"])
        archive = self.request("/api/researcher/export/consolidated.zip", token=token, as_bytes=True)
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            self.assertIsNone(bundle.testzip())
            names = set(bundle.namelist())
            self.assertTrue({"network_state_history.csv", "infrastructure_requests.csv", "intelligence_observations.csv",
                             "infrastructure_alerts.csv", "security_intelligence_results.csv", "infrastructure_deadline_events.csv",
                             "network_scenario_results.csv", "model_provenance.json", "intelligence_configuration.json",
                             "runtime_performance_summary.csv", "intelligence_integration_tests.csv",
                             "ussd-sessions.csv", "ussd-events.csv", "ussd-operations.csv", "ussd-payments.csv",
                             "ussd-ledger.csv"} <= names)
            self.assertEqual(json.loads(bundle.read("model_provenance.json"))[0]["metadata"]["reference_sample_count"], 5)

    def test_stage5b_concurrent_real_time_handsets(self):
        token = self.researcher()
        invites = [self.api("/api/researcher/invite", {"mode": "realistic", "purpose": "developer_test",
                   "intelligence": {"preset": "stable", "environment": "two_handsets"}, "subject": f"qa{index}"}, token)
                   for index in range(2)]

        def dial(index):
            device = f"concurrent_http_device_{index:04d}"
            start = time.monotonic()
            view = self.api("/api/dial", {"dial_id": f"parallel_handset_http_{index:04d}",
                            "code": "*123#", "launch": invites[index]["token"]}, device=device)
            self.assertEqual(view["phase"], "waiting")
            return self.wait(view, start, device)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(dial, range(2)))
        self.assertEqual({state["phase"] for state, _ in results}, {"ready"})
        self.assertEqual(len({state["id"] for state, _ in results}), 2)
        environment = invites[0]["config"]["environment_id"]
        report = self.api(f"/api/researcher/intelligence?environment={environment}", token=token)
        first, second = report["requests"]
        self.assertLess(abs(first["started_at"] - second["started_at"]),
                        min(first["target_delay_ms"], second["target_delay_ms"]))
        self.assertEqual(report["performance"]["all"]["responses_delivered"], 2)
        self.assertEqual({row["participant_id"] for row in report["requests"]}, {"qa0", "qa1"})
