"""USSD gateway, authoritative session state, and research records."""

import hashlib
from contextlib import nullcontext
import json
import re
import secrets
import threading
import time

from . import bank, model
from .network import DEADLINE_FAULTS, Network
from .store import connect
from .research import Research, COLLECTIONS
from .telemetry import EXPORTS, Telemetry

LANGUAGES = ("en", "rw")
EXPERIENCE = ("unknown", "new", "occasional", "frequent")
TOKEN = re.compile(r"[A-Za-z0-9_-]{24,128}")
SHORT_CODE = "*123#"


class Problem(Exception):
    def __init__(self, code, status=400, message=None):
        super().__init__(message or code)
        self.code = code
        self.status = status


class Clock:
    def __init__(self):
        self.epoch = time.time_ns()
        self.anchor = time.monotonic_ns()

    def now(self):
        return (self.epoch + time.monotonic_ns() - self.anchor) // 1_000_000


def token_hash(token):
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise Problem("invalid_key", 403)
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class Engine:
    def __init__(self, db_path, runtime, clock=None):
        self.db = connect(db_path)
        self.model = runtime
        self.clock = clock or Clock()
        self.lock = threading.RLock()
        self.network = Network(self.db, self.now())
        self.telemetry = Telemetry(self.db, self.network)
        self.research = Research(self)

    def now(self):
        return self.clock.now()

    def _event(self, session, kind, now, **data):
        self.db.execute(
            "INSERT INTO events(session_id, at, kind, screen, revision, data) VALUES (?, ?, ?, ?, ?, ?)",
            (session["id"], now, kind, session["screen"], session["revision"], model.canonical(data)),
        )

    def _session(self, sid, owner=None):
        session = self.db.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        if session is None or (owner is not None and owner != session["owner"]):
            raise Problem("session_missing", 404)
        return session

    def researcher_login(self):
        token = secrets.token_urlsafe(32)
        with self.lock, self.db:
            now = self.now()
            self.db.execute("DELETE FROM researchers WHERE expires_at <= ?", (now,))
            self.db.execute("INSERT INTO researchers VALUES (?, ?)", (token_hash(token), now + 28_800_000))
        return token

    def researcher_auth(self, token):
        with self.lock:
            record = self.db.execute("SELECT expires_at FROM researchers WHERE token_hash = ?",
                                     (token_hash(token),)).fetchone()
            if record is None or record["expires_at"] <= self.now():
                raise Problem("researcher_required", 403)

    def researcher_logout(self, token):
        with self.lock, self.db:
            self.db.execute("DELETE FROM researchers WHERE token_hash = ?", (token_hash(token),))

    def _allocate(self):
        existing = self.db.execute("SELECT position, timeout FROM assignments ORDER BY position LIMIT 1").fetchone()
        if existing is None:
            block = [30, 45, 60]
            secrets.SystemRandom().shuffle(block)
            self.db.executemany("INSERT INTO assignments VALUES (?, ?)", enumerate(block))
            return self._allocate()
        self.db.execute("DELETE FROM assignments WHERE position = ?", (existing["position"],))
        return existing["timeout"]

    def invite(self, spec, *, _token=None):
        spec = dict(spec)
        subject = spec.get("subject", "")
        experience = spec.get("experience", "unknown")
        language = spec.get("language")
        mode = spec.get("mode", "controlled")
        if mode == "realistic":
            spec.setdefault("profile", "intelligent")
        purpose = spec.get("purpose", "study" if mode == "controlled" else "demonstration")
        seed = spec.get("seed")
        if not isinstance(subject, str) or (subject and not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", subject)):
            raise ValueError("Use a pseudonym with 1–32 letters, digits, underscores or hyphens.")
        if experience not in EXPERIENCE or language not in (*LANGUAGES, None):
            raise ValueError("Choose a supported language and experience category.")
        if purpose not in ("study", "drill", "demonstration", "pilot", "developer_test") or (mode != "controlled" and purpose == "study"):
            raise ValueError("Study invitations require controlled mode.")
        if seed is not None and (type(seed) is not int or not 0 <= seed <= 2**32 - 1):
            raise ValueError("Seed must be an integer from 0 to 4294967295.")
        replay = spec.get("replay_session")
        with self.lock, (self.db if _token is None else nullcontext()):
            if spec.get("timeout") == "balanced":
                if mode != "controlled" or purpose != "study" or replay:
                    raise ValueError("Balanced assignment is available for controlled study invitations.")
                spec["timeout"] = self._allocate()
            source_config = None
            if replay:
                if not isinstance(replay, str):
                    raise ValueError("Invalid recording identifier.")
                source = self._session(replay)
                if source["phase"] != "closed":
                    raise ValueError("Close the source handset session before replaying it.")
                source_config = json.loads(source["config"])
                source_plans = self.network.recorded(replay)
                trace = [source_plans.get(row["op"]) or {key: row[key] for key in ("target_ms", "wait_ms", "fault")}
                         for row in self.db.execute(
                             "SELECT op,target_ms,wait_ms,fault FROM operations WHERE session_id=? ORDER BY op", (replay,)
                         )]
                if not trace:
                    raise ValueError("The session has no recorded infrastructure operations.")
                seed = source["seed"]
            config = model.configuration(spec, self.model, source_config)
            if replay:
                config["replay_source"] = replay
                if "intelligence_model" in config:
                    config, seed = self.network.configure(config, spec, self.now(), replay=replay)
            elif mode == "controlled":
                seed, trace = None, []
            elif config["profile"] == "intelligent":
                config, seed = self.network.configure(config, spec, self.now())
                trace = []
            else:
                seed = secrets.randbits(32) if seed is None else seed
                trace = model.FIXTURE_TRACE if config["profile"] == "fixture" else self.model.start_session(seed)
            token = _token or secrets.token_urlsafe(32)
            self.db.execute(
                """INSERT INTO invitations (token_hash, subject, experience, purpose, language, config,
                seed, trace, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (token_hash(token), subject, experience, purpose, language, model.canonical(config),
                 seed, model.canonical(trace), self.now()),
            )
        return {"token": token, "config": config, "seed": seed}

    def _invitation(self, token, owner):
        row = self.db.execute("SELECT * FROM invitations WHERE token_hash=?", (token_hash(token),)).fetchone()
        if row is None or row["owner"] not in (None, owner):
            raise Problem("invite_unavailable", 403)
        return row

    def invitation_language(self, token, device):
        with self.lock:
            return self._invitation(token, token_hash(device))["language"]

    def invitation_info(self, token, device):
        with self.lock:
            row = self._invitation(token, token_hash(device))
            trial = self.research.trial(row["token_hash"])
            if trial is not None: self.research.guard_trial(trial)
            return {"language":row["language"], "study_trial":self.research.public_trial(trial)}

    def dial(self, device, request, *, live=False):
        owner = token_hash(device)
        dial_id = request.get("dial_id")
        if not isinstance(dial_id, str) or not TOKEN.fullmatch(dial_id):
            raise Problem("invalid_request")
        if request.get("code") != SHORT_CODE:
            raise Problem("wrong_code")
        language = request.get("language", "en")
        if language not in LANGUAGES:
            raise Problem("invalid_request")
        if live and request.get("launch"):
            raise Problem("invalid_request")
        with self.lock, self.db:
            now = self.now()
            existing = self.db.execute("SELECT * FROM sessions WHERE owner=? AND dial_id=?",
                                       (owner, dial_id)).fetchone()
            if existing:
                if live != (existing["purpose"] == "live"):
                    raise Problem("invalid_request")
                return self._view(existing, now)
            invitation = self._invitation(request["launch"], owner) if request.get("launch") else None
            scope = invitation["token_hash"] if invitation else None
            trial = self.research.trial(scope)
            if trial is not None:
                self.research.guard_trial(trial)
                if trial["session_id"]:
                    return self._view(self._advance(self._session(trial["session_id"],owner),now),now)
            active = self.db.execute(
                """SELECT * FROM sessions WHERE owner=? AND invitation IS ? AND phase!='closed'
                   AND (purpose='live')=? LIMIT 1""",
                (owner, scope, live),
            ).fetchone()
            if active:
                active = self._advance(active, now)
                if active["phase"] != "closed":
                    return self._view(active, now)
            config = model.configuration({}, self.model)
            seed, trace, anchor = None, "[]", now
            subject, experience, purpose = "", "unknown", "practice"
            if live:
                if not self.network.adapter.available or self.network.active() is None:
                    raise Problem("intelligence_unavailable", 503)
                spec = {"mode": "realistic", "profile": "intelligent", "timeout": 45,
                        "intelligence": {"environment": "live-handset", "preset": "stable"}}
                config = model.configuration(spec, self.model)
                config["wallet_menu"] = True
                config, seed = self.network.configure(config, spec, now)
                purpose = "live"
            elif invitation:
                language = invitation["language"] or language
                subject, experience, purpose = (invitation[key] for key in ("subject", "experience", "purpose"))
                config, seed, trace = json.loads(invitation["config"]), invitation["seed"], invitation["trace"]
                anchor = invitation["first_started_at"] if invitation["first_started_at"] is not None else now
                self.db.execute("UPDATE invitations SET owner=?, language=?, first_started_at=? WHERE token_hash=?",
                                (owner, language, anchor, scope))
            sid = secrets.token_urlsafe(18)
            overall = now + int(config["overall_ms"]) if config["overall_ms"] else None
            self.db.execute(
                """INSERT INTO sessions (id, owner, dial_id, invitation, subject, experience, purpose, language,
                config, trace, seed, started_at, recovery_anchor, overall_at, phase, screen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', 'main')""",
                (sid, owner, dial_id, scope, subject, experience, purpose, language,
                 model.canonical(config), trace, seed, now, anchor, overall),
            )
            if trial is not None:
                self.db.execute("UPDATE study_trials SET session_id=? WHERE invitation=?",(sid,scope))
            bank.open_accounts(self.db, sid)
            session = self._session(sid)
            if "intelligence_model" in config:
                if not self.network.adapter.available:
                    raise Problem("intelligence_unavailable", 503)
                self.network.open(sid, config, now)
            self._event(session, "dial", now)
            return self._view(self._schedule(session, now), now)

    def _schedule(self, session, now):
        config = json.loads(session["config"])
        index = session["op"] + 1
        if "intelligence_model" in config and not self.network.adapter.available:
            self._event(session, "intelligence_unavailable", now, operation=index)
            return self._close(session, now, "connection_error", "intelligence_unavailable")
        try:
            trace = json.loads(session["trace"])
            if "intelligence_model" in config:
                recorded = config["profile"] == "recorded"
                if recorded and index >= len(trace):
                    raise model.TraceExhausted
                plan = self.network.plan(session, config, index, now, trace[index] if recorded else None)
            else:
                plan = model.plan_operation(config, trace, session["seed"], index, now, session["recovery_anchor"])
        except model.TraceExhausted:
            self._event(session, "trace_exhausted", now, operation=index)
            return self._close(session, now, "connection_error", "trace_exhausted")
        self.db.execute(
            """INSERT INTO operations (session_id, op, requested_at, target_ms, wait_ms, fault)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (session["id"], index, now, plan["target_ms"], plan["wait_ms"], plan["fault"]),
        )
        self.db.execute("UPDATE sessions SET op=?, ready_at=? WHERE id=?",
                        (index, now + int(plan["wait_ms"]), session["id"]))
        event_plan = dict(plan)
        if "operation" in event_plan:
            event_plan["model_operation"] = event_plan.pop("operation")
        self._event(session, "operation_scheduled", now, operation=index, **event_plan)
        if "intelligence_model" in config and session["screen"] == "authorization" and not plan["fault"]:
            record = bank.authorize(self.db, session, config, now, now + int(plan["wait_ms"]))
            self._event(session, "payment_status", now, status=record["status"], reference=record["reference"])
        return self._session(session["id"])

    def _finish_operation(self, session, now, result):
        record = self.db.execute("SELECT requested_at FROM operations WHERE session_id=? AND op=?",
                                 (session["id"], session["op"])).fetchone()
        if record:
            actual = max(0, now - record["requested_at"])
            finished = self.db.execute(
                """UPDATE operations SET completed_at=?, actual_ms=?, result=?
                WHERE session_id=? AND op=? AND completed_at IS NULL""",
                (now, actual, result, session["id"], session["op"]),
            )
            if finished.rowcount:
                self._event(session, "operation_finished", now, operation=session["op"], actual_ms=actual, result=result)
                self.network.observe(session, now, actual, result)

    def _end_exposure(self, session, now, reason):
        if session["exposure_at"] is None:
            return
        end = min(now, session["deadline"], session["overall_at"] or now)
        self._event(session, "unattended_ended", now, duration_ms=max(0, end - session["exposure_at"]),
                    reason=reason)
        self.db.execute("UPDATE sessions SET exposure_at=NULL WHERE id=?", (session["id"],))

    def _close(self, session, now, screen, outcome):
        if session["ready_at"] is not None:
            self._finish_operation(session, now, outcome)
        self._end_exposure(session, now, outcome)
        self.db.execute(
            """UPDATE sessions SET phase='closed', screen=?, outcome=?, ended_at=?, notice=NULL,
            ready_at=NULL, deadline=NULL, visible_at=NULL, overall_at=NULL WHERE id=?""",
            (screen, outcome, now, session["id"]),
        )
        closed = self._session(session["id"])
        self._event(closed, "session_ended", now, outcome=outcome, previous_screen=session["screen"])
        return closed

    def _advance(self, session, now):
        sid = session["id"]
        if session["phase"] == "closed":
            return session
        if session["deadline"] is not None and now >= session["deadline"] and (
                session["overall_at"] is None or session["deadline"] <= session["overall_at"]):
            self._event(session, "prompt_expired", now, deadline=session["deadline"],
                        response_window_ms=session["deadline"] - session["visible_at"])
            return self._close(session, now, "expired", "user_timeout")
        if session["ready_at"] is not None:
            infrastructure = self.network.deadline(session)
            if infrastructure and infrastructure["deadline_at"] is not None:
                deadline = infrastructure["deadline_at"]
                if now >= deadline and (session["overall_at"] is None or deadline < session["overall_at"]):
                    fault = DEADLINE_FAULTS[0 if session["op"] == 0 else 1]
                    return self._close(session, now, "connection_error", fault)
        if session["overall_at"] is not None and now >= session["overall_at"]:
            return self._close(session, now, "expired", "overall_timeout")
        if session["ready_at"] is None or now < session["ready_at"]:
            return session
        op = self.db.execute("SELECT fault FROM operations WHERE session_id=? AND op=?",
                             (sid, session["op"])).fetchone()
        fault = op["fault"]
        self._finish_operation(session, now, fault or "delivered")
        self.db.execute("UPDATE sessions SET ready_at=NULL WHERE id=?", (sid,))
        session = self._session(sid)
        if fault:
            return self._close(session, now, "unavailable" if fault == "unavailable" else "connection_error", fault)
        if session["screen"] == "authorization":
            payment = bank.find_payment(self.db, sid)
            if payment is None:
                payment = bank.payment(self.db, session, json.loads(session["config"]), now)
                self._event(session, "payment_status", now, status=payment["status"], reference=payment["reference"])
            elif payment["status"] == "authorized":
                payment = self._release_payment(session, payment, now)
            return self._close(session, now, "payment", f'payment_{payment["status"]}')
        if session["screen"] == "pin_locked":
            return self._close(session, now, "pin_locked", "pin_locked")
        if session["screen"] in ("balance", "history"):
            return self._close(session, now, session["screen"], session["screen"] + "_viewed")
        self.db.execute("UPDATE sessions SET phase='ready' WHERE id=?", (sid,))
        self._event(session, "prompt_ready", now)
        return self._session(sid)

    def _settle_due(self, now):
        for row in self.db.execute("SELECT * FROM payments WHERE due_at <= ? ORDER BY due_at", (now,)).fetchall():
            if row["status"] == "authorized":
                self._release_payment(self._session(row["session_id"]), row, now)
                continue
            result = row["planned_result"] if row["status"] == "pending" else "reversed"
            bank.settle(self.db, row, result, now)
            self._event(self._session(row["session_id"]), "payment_status", now,
                        status=result, reference=row["reference"])

    def _release_payment(self, session, record, now):
        payment = bank.release(self.db, record, json.loads(session["config"]), now)
        self._event(session, "payment_status", now, status=payment["status"], reference=payment["reference"])
        return payment

    def tick(self):
        with self.lock, self.db:
            now = self.now()
            due = self.db.execute(
                """SELECT * FROM sessions WHERE ready_at <= ? OR deadline <= ? OR overall_at <= ?""",
                (now, now, now),
            ).fetchall()
            for session in due:
                self._advance(session, now)
            self._settle_due(now)

    def _view(self, session, now):
        config = json.loads(session["config"])
        phase = session["phase"]
        screen = session["screen"] if phase != "waiting" else "waiting"
        result = {"id": session["id"], "phase": phase, "screen": screen, "revision": session["revision"],
                  "language": session["language"], "notice": session["notice"] if phase != "waiting" else None}
        trial = self.research.trial(session["invitation"])
        if trial is not None:
            result["study_trial"] = self.research.public_trial(trial)
            result["feedback_submitted"] = bool(self.db.execute("SELECT 1 FROM study_feedback WHERE session_id=?",(session["id"],)).fetchone())
        if screen == "main" and config.get("wallet_menu"):
            result["screen"] = "wallet_main"
        if phase == "waiting":
            result["processing"] = session["screen"] == "authorization"
        if screen in ("review", "pin"):
            result.update(recipient=session["recipient"], amount=session["amount"])
        if phase == "input":
            result["remaining_ms"] = max(0, session["deadline"] - now)
        if phase == "closed" and screen == "payment":
            record = bank.find_payment(self.db, session["id"])
            result["payment"] = {key: record[key] for key in ("reference", "recipient", "amount", "status")}
            result["payment_updates"] = record["due_at"] is not None
        if phase == "closed" and screen in ("connection_error", "expired", "cancelled"):
            if bank.find_payment(self.db, session["id"]) is not None:
                result["screen"] = "transfer_disconnected"
        if phase == "closed" and screen == "balance":
            result.update(bank.live_wallet(self.db, session["owner"]) if session["purpose"] == "live"
                          else {"balance": bank.BALANCE, "available": bank.BALANCE})
        if phase == "closed" and screen == "history":
            result["history"] = bank.live_history(self.db, session["owner"]) if session["purpose"] == "live" else []
        if config["mode"] == "diagnostic" and config["countdown"]:
            result["countdown"] = True
            result["operation"] = session["op"]
            result["outcome"] = session["outcome"]
        return result

    def state(self, sid, device):
        owner = token_hash(device)
        with self.lock, self.db:
            now = self.now()
            session = self._advance(self._session(sid, owner), now)
            return self._view(session, now)

    def action(self, sid, device, kind, request):
        owner = token_hash(device)
        revision = request.get("revision")
        if type(revision) is not int:
            raise Problem("invalid_request")
        with self.lock, self.db:
            now = self.now()
            session = self._advance(self._session(sid, owner), now)
            if session["revision"] != revision or session["phase"] == "closed":
                return self._view(session, now)
            if kind == "cancel":
                session = self._close(session, now, "cancelled", "cancelled")
            elif kind == "visible" and session["phase"] == "ready":
                config = json.loads(session["config"])
                deadline = now + config["timeout_ms"]
                self.db.execute("UPDATE sessions SET phase='input', visible_at=?, deadline=? WHERE id=?",
                                (now, deadline, sid))
                self._event(session, "prompt_visible", now, deadline=deadline)
                session = self._session(sid)
            elif kind == "reply" and session["phase"] == "input":
                value = request.get("value")
                if not isinstance(value, str) or len(value) > 32:
                    raise Problem("invalid_request")
                config = json.loads(session["config"])
                available = bank.live_wallet(self.db, owner)["available"] if session["purpose"] == "live" else bank.BALANCE
                screen, notice, changes = bank.decision(session, value.strip(),
                                                        wallet_menu=config.get("wallet_menu", False),
                                                        available=available)
                corrections = request.get("corrections")
                browser_ms = request.get("browser_ms")
                corrections = corrections if type(corrections) is int and 0 <= corrections <= 10_000 else None
                browser_ms = browser_ms if type(browser_ms) is int and 0 <= browser_ms <= 600_000 else None
                self._event(session, "reply_received", now, response_ms=now - session["visible_at"],
                            accepted=notice is None and screen != "pin_locked", result=notice or screen,
                            corrections=corrections, browser_ms=browser_ms)
                self._end_exposure(session, now, "reply")
                recipient = changes.get("recipient", session["recipient"])
                amount = changes.get("amount", session["amount"])
                attempts = changes.get("pin_attempts", session["pin_attempts"])
                self.db.execute(
                    """UPDATE sessions SET phase='waiting', screen=?, notice=?, visible_at=NULL, deadline=NULL,
                    revision=revision+1, recipient=?, amount=?, pin_attempts=? WHERE id=?""",
                    (screen, notice, recipient, amount, attempts, sid),
                )
                session = self._schedule(self._session(sid), now)
            return self._view(session, now)

    def exposure(self, sid, mark):
        if mark not in ("start", "end"):
            raise ValueError("Choose start or end.")
        with self.lock, self.db:
            now = self.now()
            session = self._advance(self._session(sid), now)
            if session["purpose"] != "drill":
                raise Problem("drill_required", 409)
            if session["phase"] != "input":
                raise Problem("input_required", 409)
            if mark == "start" and session["exposure_at"] is None:
                remaining = session["deadline"] - now
                if session["overall_at"] is not None:
                    remaining = min(remaining, session["overall_at"] - now)
                self.db.execute("UPDATE sessions SET exposure_at=? WHERE id=?", (now, sid))
                self._event(session, "unattended_started", now, remaining_ms=remaining,
                            pin_required=True)
            elif mark == "end":
                self._end_exposure(session, now, "observer_return")
            return {"ok": True}

    def dashboard(self):
        with self.lock:
            sessions = self.db.execute(
                """SELECT s.id,s.subject,s.experience,s.purpose,s.language,s.config,s.seed,s.started_at,
                s.ended_at,s.phase,s.screen,s.outcome,s.deadline,s.exposure_at,p.status AS payment
                FROM sessions s LEFT JOIN payments p ON p.session_id=s.id ORDER BY s.started_at DESC LIMIT 40"""
            ).fetchall()
            recent = []
            for row in sessions:
                session = dict(row)
                config = json.loads(session.pop("config"))
                session.update({k: config[k] for k in ("profile", "mode", "version", "timeout_ms")})
                recent.append(session)
            counts = [dict(row) for row in self.db.execute(
                """SELECT CAST(json_extract(config, '$.timeout_ms') AS INTEGER) / 1000 AS timeout,
                COUNT(*) AS started, SUM(phase='closed') AS ended, SUM(outcome IS 'user_timeout') AS expired,
                SUM(outcome IS 'payment_success') AS completed
                FROM sessions WHERE purpose='study' GROUP BY timeout ORDER BY timeout"""
            )]
            stats = dict(self.db.execute(
                """SELECT (SELECT COUNT(*) FROM sessions WHERE phase!='closed') AS active,
                (SELECT COUNT(*) FROM sessions) AS sessions,
                (SELECT COUNT(*) FROM payments WHERE status IN ('authorized','pending')) AS pending,
                (SELECT AVG(actual_ms) FROM operations WHERE result='delivered') AS response_ms,
                (SELECT COUNT(*) FROM events WHERE kind='unattended_started') AS exposure_marks"""
            ).fetchone())
            events = [dict(row) for row in self.db.execute(
                """SELECT id,session_id,at,kind,screen,data FROM events ORDER BY id DESC LIMIT 28"""
            )]
        return {"stats": stats, "sessions": recent, "counts": counts, "events": events,
                "model": self.model.metadata, "profiles": model.PROFILES, "now": self.now()}

    def records(self, collection, sid=None):
        if collection in COLLECTIONS and sid is None:
            with self.lock:
                return self.research.records(collection)
        if collection in EXPORTS and sid is None:
            with self.lock:
                return self.telemetry.records(collection)
        queries = {
            "sessions": """SELECT s.id,s.subject,s.experience,s.purpose,s.language,s.config,s.trace,s.seed,
                           substr(s.invitation,1,16) AS trial_id,
                           s.started_at,s.ended_at,s.phase,s.screen,s.outcome,s.op,p.status AS payment_status
                           FROM sessions s LEFT JOIN payments p ON p.session_id=s.id""",
            "events": "SELECT * FROM events",
            "operations": "SELECT * FROM operations",
            "payments": "SELECT * FROM payments",
            "ledger": "SELECT * FROM ledger",
        }
        if collection not in queries:
            raise Problem("unknown_export", 404)
        query = queries[collection]
        if sid:
            query += " WHERE " + ("s.id" if collection == "sessions" else "session_id") + "=?"
        query += " ORDER BY " + ("s.started_at,s.id" if collection == "sessions" else "1,2")
        with self.lock:
            cursor = self.db.execute(query, (sid,) if sid else ())
            return [field[0] for field in cursor.description], [dict(row) for row in cursor]

    def detail(self, sid):
        with self.lock:
            self._session(sid)
            result = {name: self.records(name, sid)[1] for name in (
                "sessions", "events", "operations", "payments", "ledger"
            )}
            result["accounts"] = [dict(row) for row in self.db.execute(
                "SELECT account,balance FROM accounts WHERE session_id=? ORDER BY account", (sid,)
            )]
            result["intelligence"] = self.network.recorded(sid)
            return result

    def intelligence_dashboard(self, environment=None):
        with self.lock:
            return self.telemetry.snapshot(self.now(), environment)

    def import_intelligence(self, raw):
        if not isinstance(raw, str):
            raise ValueError("Provide Stage 4C profile JSON text.")
        with self.lock, self.db:
            return self.network.import_model(raw.encode("utf-8"), self.now())

    def synthetic_diagnostic(self, spec):
        with self.lock, self.db:
            return self.network.synthetic(spec, self.now())
