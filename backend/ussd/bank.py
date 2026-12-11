"""Pure banking menu decisions and paired postings to a per-session ledger."""

import hmac
import re
import secrets

RECIPIENTS = ("0000000123", "0000000456", "0000000789")
TASK_AMOUNT = 1500
DUMMY_PIN = "2468"
BALANCE = 25_000
PROMPTS = ("main", "recipient", "amount", "review", "pin")


def decision(session, value, *, wallet_menu=False, available=BALANCE):
    screen = session["screen"]
    if screen == "main":
        if wallet_menu and value in ("2", "3"):
            return ("balance_pin" if value == "2" else "history_pin"), None, {}
        return ("recipient", None, {}) if value == "1" else ("main", "invalid_option", {})
    if screen == "recipient":
        if value not in RECIPIENTS:
            return "recipient", "invalid_recipient", {}
        return "amount", None, {"recipient": value}
    if screen == "amount":
        if not re.fullmatch(r"[0-9]{1,9}", value) or int(value) == 0:
            return "amount", "invalid_amount", {}
        if int(value) > available:
            return "amount", "insufficient_balance", {}
        return "review", None, {"amount": int(value)}
    if screen == "review":
        if value == "1":
            return "pin", None, {}
        if value == "2":
            return "recipient", None, {"recipient": None, "amount": None}
        return "review", "invalid_option", {}
    if screen in ("pin", "balance_pin", "history_pin"):
        if hmac.compare_digest(value.encode("utf-8"), DUMMY_PIN.encode("ascii")):
            if screen == "balance_pin":
                return "balance", None, {}
            if screen == "history_pin":
                return "history", None, {}
            if session["amount"] > available:
                return "amount", "insufficient_balance", {}
            return "authorization", None, {}
        attempts = session["pin_attempts"] + 1
        if attempts >= 3:
            return "pin_locked", None, {"pin_attempts": attempts}
        return screen, "invalid_pin", {"pin_attempts": attempts}
    raise RuntimeError("Expected an input prompt.")


def open_accounts(db, session_id):
    balances = [(session_id, "sender", BALANCE)]
    balances.extend((session_id, recipient, 0) for recipient in RECIPIENTS)
    db.executemany("INSERT INTO accounts VALUES (?, ?, ?)", balances)


def live_wallet(db, owner):
    posted = db.execute(
        """SELECT COALESCE(SUM(l.delta),0) FROM ledger l JOIN sessions s ON s.id=l.session_id
           WHERE s.owner=? AND s.purpose='live' AND l.account='sender'""", (owner,),
    ).fetchone()[0]
    held = db.execute(
        """SELECT COALESCE(SUM(p.amount),0) FROM payments p JOIN sessions s ON s.id=p.session_id
           WHERE s.owner=? AND s.purpose='live' AND p.status IN ('authorized','pending')""", (owner,),
    ).fetchone()[0]
    return {"balance": BALANCE + posted, "available": BALANCE + posted - held}


def live_history(db, owner):
    return [dict(row) for row in db.execute(
        """SELECT p.reference,p.amount,p.status FROM payments p JOIN sessions s ON s.id=p.session_id
           WHERE s.owner=? AND s.purpose='live' ORDER BY p.created_at DESC,p.reference DESC LIMIT 3""", (owner,),
    )]


def payment(db, session, config, now):
    scenario = config["payment"]
    status = "pending" if scenario.startswith("pending_") else scenario
    due = now + int(config["settlement_ms"]) if status == "pending" else None
    reference = "LM-" + secrets.token_hex(8).upper()
    db.execute(
        """INSERT INTO payments VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)""",
        (session["id"], reference, session["recipient"], session["amount"], status, now, now,
         due, scenario.removeprefix("pending_"), int(config["reversal_ms"])),
    )
    if status == "success":
        settle(db, find_payment(db, session["id"]), "success", now)
    return find_payment(db, session["id"])


def find_payment(db, session_id):
    return db.execute("SELECT * FROM payments WHERE session_id = ?", (session_id,)).fetchone()


def authorize(db, session, config, now, due):
    reference = "LM-" + secrets.token_hex(8).upper()
    db.execute(
        """INSERT INTO payments VALUES (?,?,?,?, 'authorized',?,NULL,?,?,?,?)""",
        (session["id"], reference, session["recipient"], session["amount"], now, now, due,
         config["payment"].removeprefix("pending_"), int(config["reversal_ms"])),
    )
    return find_payment(db, session["id"])


def release(db, record, config, now):
    if config["payment"].startswith("pending_"):
        delay = int(config["settlement_ms"])
        db.execute("UPDATE payments SET status='pending',updated_at=?,due_at=? WHERE session_id=?",
                   (now, now + delay, record["session_id"]))
    else:
        settle(db, record, record["planned_result"], now)
    return find_payment(db, record["session_id"])


def settle(db, record, status, now):
    sid = record["session_id"]
    due = None
    posted = record["posted_at"]
    if status in ("success", "reversed"):
        forward = status == "success"
        debit, credit = ("sender", record["recipient"]) if forward else (record["recipient"], "sender")
        for account, delta in ((debit, -record["amount"]), (credit, record["amount"])):
            db.execute("UPDATE accounts SET balance = balance + ? WHERE session_id = ? AND account = ?",
                       (delta, sid, account))
            db.execute("INSERT INTO ledger VALUES (?, ?, ?, ?, ?)", (sid, status, account, delta, now))
        if forward:
            posted = now
            if record["reversal_ms"]:
                due = now + record["reversal_ms"]
    db.execute("UPDATE payments SET status=?, posted_at=?, updated_at=?, due_at=? WHERE session_id=?",
               (status, posted, now, due, sid))
