import json
import pathlib
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from backend.ussd.__main__ import Handler
from backend.ussd.engine import Engine
from backend.ussd.model import Model
from security.handset_observations import prepare, reconcile
from security.run import Runner, load_schedule

ROOT = pathlib.Path(__file__).resolve().parents[1]


class SecurityExtensionTests(unittest.TestCase):
    def test_schedule_and_isolated_virtual_qa(self):
        self.assertEqual(len(load_schedule()), 90)
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            output = root / "qa"
            summary = Runner(output, fast=True).run()

            self.assertEqual(summary["backend_passed"], 90)
            self.assertEqual(summary["controls_passed"], 12)
            self.assertEqual(summary["observations"], 180)
            self.assertEqual(summary["handset_observations"], 0)
            self.assertTrue((output / "dashboard.html").is_file())
            with self.assertRaises(FileExistsError):
                Runner(output, fast=True)

            template = root / "manual.csv"
            prepare(template)
            self.assertEqual(len(template.read_text(encoding="utf-8").splitlines()), 181)

            reconciled = root / "manual"
            reconcile(output / "security.sqlite3", template, reconciled, 1000)
            report = json.loads((reconciled / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["valid_observations"], 0)

    def test_dedicated_security_handset_hides_task_details(self):
        engine = Engine(
            ":memory:",
            Model.load_profile(ROOT / "backend" / "ussd" / "profiles" / "reference.json"),
        )
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.engine = engine
            server.password = b"disposable-test-password"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                with urllib.request.urlopen(base + "/security-handset") as response:
                    security_page = response.read().decode("utf-8")
                self.assertIn('id="screen-message"', security_page)
                for detail in ("2468", "0000000123", "1,500 RWF"):
                    self.assertNotIn(detail, security_page)

                with urllib.request.urlopen(base + "/") as response:
                    practice_page = response.read().decode("utf-8")
                self.assertIn("2468", practice_page)
                self.assertIn("0000000123", practice_page)
            finally:
                server.shutdown()
                thread.join()
                engine.db.close()
