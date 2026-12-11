import unittest

from backend.ussd import bank
from backend.ussd.engine import Engine, Problem, token_hash
from backend.ussd.intelligence import REFERENCE
from backend.ussd.model import Model


class Clock:
    def __init__(self):
        self.value = 1_800_000_000_000

    def now(self):
        return self.value


class LiveHandsetTests(unittest.TestCase):
    device = "interactive_wallet_device_0001"
    other = "interactive_wallet_device_0002"

    def setUp(self):
        self.clock = Clock()
        self.engine = Engine(":memory:", Model.load_profile(REFERENCE), self.clock)
        self.addCleanup(self.engine.db.close)
        self.counter = 0

    def start(self, device=None, *, live=True, code="*123#", launch=None):
        self.counter += 1
        return self.engine.dial(device or self.device, {
            "dial_id": f"interactive_dial_reference_{self.counter}", "code": code, "launch": launch,
        }, live=live)

    def receive(self, state, device=None):
        self.assertEqual(state["phase"], "waiting")
        device = device or self.device
        [operation] = self.engine.detail(state["id"])["operations"][-1:]
        self.clock.value += int(operation["wait_ms"])
        self.engine.tick()
        state = self.engine.state(state["id"], device)
        if state["phase"] == "ready":
            state = self.engine.action(state["id"], device, "visible", {"revision": state["revision"]})
        return state

    def reply(self, state, value, device=None, *, receive=True):
        device = device or self.device
        next_view = self.engine.action(state["id"], device, "reply", {"revision": state["revision"], "value": value})
        return self.receive(next_view, device) if receive else next_view

    def transfer(self, state, amount="1500", *, receive=True):
        for entry in ("1", bank.RECIPIENTS[0], amount, "1"):
            state = self.reply(state, entry)
        return self.reply(state, bank.DUMMY_PIN, receive=receive)

    def test_manual_transfer_changes_balance_and_recent_transfers(self):
        start = self.start()
        self.assertNotIn("payment", start)
        state = self.receive(start)
        self.assertEqual(state["screen"], "wallet_main")
        completed = self.transfer(state)
        self.assertEqual(completed["payment"]["status"], "success")
        reference = completed["payment"]["reference"]
        start = self.receive(self.start())
        pin = self.reply(start, "2")
        self.assertEqual(pin["screen"], "balance_pin")
        self.assertNotIn("balance", pin)
        self.assertEqual(self.reply(pin, bank.DUMMY_PIN)["balance"], 23_500)
        state = self.receive(self.start())
        pin = self.reply(state, "3")
        self.assertEqual(pin["screen"], "history_pin")
        self.assertEqual(self.reply(pin, bank.DUMMY_PIN)["history"],
                         [{"reference": reference, "amount": 1500, "status": "success"}])

    def test_two_handsets_and_controlled_invitation_are_isolated(self):
        study = self.engine.invite({"mode": "controlled", "timeout": 60})
        formal = self.start(live=False, launch=study["token"])
        live = self.start()
        self.assertNotEqual(live["id"], formal["id"])
        formal = self.receive(formal)
        self.assertEqual(formal["screen"], "main")
        self.assertEqual(formal["remaining_ms"], 60_000)
        self.assertEqual(self.reply(formal, "2")["notice"], "invalid_option")
        live = self.engine.state(live["id"], self.device)
        if live["phase"] == "waiting":
            live = self.receive(live)
        else:
            live = self.engine.action(live["id"], self.device, "visible", {"revision": live["revision"]})
        self.transfer(live)
        other = self.receive(self.start(device=self.other), self.other)
        other = self.reply(other, "2", self.other)
        self.assertEqual(self.reply(other, bank.DUMMY_PIN, self.other)["balance"], 25_000)
        rows = self.engine.dashboard()["counts"]
        self.assertEqual([(row["timeout"], row["started"]) for row in rows], [(60, 1)])

    def test_live_dial_pin_and_pending_wallet_checks(self):
        with self.assertRaisesRegex(Problem, "wrong_code"):
            self.start(code="123")
        state = self.receive(self.start())
        waiting = self.transfer(state, "24000", receive=False)
        wallet = bank.live_wallet(self.engine.db, token_hash(self.device))
        self.assertEqual(wallet, {"balance": 25_000, "available": 1_000})
        self.receive(waiting)
        next_view = self.receive(self.start())
        for entry in ("1", bank.RECIPIENTS[0], "1001"):
            next_view = self.reply(next_view, entry)
        self.assertEqual(next_view["notice"], "insufficient_balance")
        self.engine.action(next_view["id"], self.device, "cancel", {"revision": next_view["revision"]})
        menu = self.receive(self.start())
        pin = self.reply(menu, "3")
        denied = self.reply(pin, "9999")
        self.assertEqual(denied["notice"], "invalid_pin")
        self.assertNotIn("history", denied)
