"""Transactional Stage 4C environments, deadlines, observations, and alerts."""

import copy
import json
import math
import random
import statistics

from . import intelligence as intel
from .model import canonical, digest

DEADLINE_FAULTS = ("connection_deadline", "application_deadline")


class Network:
    def __init__(self, db, now):
        self.db = db
        self.models = {}
        self.adapter = intel.Adapter()
        with db:
            if not self.adapter.available:
                self.alert("model_unavailable", now, {"reason": "Reviewed Stage 4C runtime missing"}, present=True)
            elif intel.PROFILE.is_file():
                try:
                    self.import_model(intel.PROFILE.read_bytes(), now, activate=self.active() is None)
                except (ValueError, OSError) as exc:
                    self.alert("model_unavailable", now, {"reason": str(exc)}, present=self.active() is None)
            elif self.active() is None:
                self.alert("model_unavailable", now, {"reason": "Stage 4C profile file missing"}, present=True)

    def active(self):
        setting = self.db.execute("SELECT value FROM intelligence_settings WHERE name='active_model'").fetchone()
        return setting["value"] if setting else None

    def model(self, checksum):
        if checksum not in self.models:
            record = self.db.execute("SELECT profile,metadata FROM model_versions WHERE checksum=?", (checksum,)).fetchone()
            if record is None:
                raise ValueError("Stage 4C intelligence model is unavailable.")
            self.models[checksum] = json.loads(record["profile"]), json.loads(record["metadata"])
        return self.models[checksum]

    def import_model(self, raw, now, activate=True):
        if not self.adapter.available:
            raise ValueError("Stage 4C runtime is unavailable.")
        data = intel.profile(raw)
        checksum = intel.sha(raw)
        bundled = intel.PROFILE.is_file() and checksum == intel.sha(intel.PROFILE.read_bytes())
        metadata = intel.metadata(data, checksum, bundled)
        result = self.db.execute("INSERT OR IGNORE INTO model_versions VALUES (?,?,?,?)",
                                 (checksum, canonical(data), canonical(metadata), now))
        if result.rowcount:
            self.db.execute("INSERT INTO model_version_events(checksum,action,at) VALUES (?,'imported',?)", (checksum, now))
        if activate and self.active() != checksum:
            self.db.execute(
                """INSERT INTO intelligence_settings VALUES ('active_model',?,?)
                ON CONFLICT(name) DO UPDATE SET value=excluded.value, changed_at=excluded.changed_at""",
                (checksum, now),
            )
            self.db.execute("INSERT INTO model_version_events(checksum,action,at) VALUES (?,'activated',?)", (checksum, now))
            self.alert("model_unavailable", now, {}, present=False)
            self.alert("independent_validation_pending", now,
                       {"checksum": checksum, "status": data["independent_validation"]}, present=True)
        return metadata

    def configure(self, config, spec, now, replay=None):
        if not self.adapter.available:
            raise ValueError("Stage 4C runtime is unavailable.")
        if replay is None:
            checksum = self.active()
            data, metadata = self.model(checksum)
            if config["mode"] not in ("realistic", "diagnostic"):
                raise ValueError("Intelligent scenarios require emulation or diagnostic mode.")
            network = intel.scenario(spec, data, config["mode"])
            defaults = {"connection_deadline": ("gateway_ms", 700),
                        "application_deadline": ("application_ms", 200)}
            setting = defaults.get(network["preset"])
            if setting and setting[0] not in spec:
                config[setting[0]] = setting[1]
            for name in ("gateway_ms", "application_ms", "overall_ms"):
                if config[name] != int(config[name]):
                    raise ValueError("Infrastructure deadlines must be whole milliseconds.")
            env_id = digest({"mode": config["mode"], "model": checksum, "network": network})[:24]
        else:
            checksum = config["intelligence_model"]
            _, metadata = self.model(checksum)
            network = config["intelligence"]
            env_id = digest({"replay_source": replay, "model": checksum})[:24]
        config.update(intelligence=network, intelligence_model=checksum, model=metadata, environment_id=env_id)
        versionable = {key: value for key, value in config.items() if key not in ("version", "scenario_id")}
        scenario_id = digest(versionable)
        config.update(scenario_id=scenario_id, version=f"intelligence-1-{scenario_id[:12]}")
        self.db.execute("INSERT OR IGNORE INTO scenario_configurations VALUES (?,?,?,?,?,?,?)",
                        (scenario_id, env_id, checksum, config["mode"], network["preset"], canonical(config), now))
        return config, network["seed"]

    def _environment(self, config, data, now):
        ident = config["environment_id"]
        settings = config["intelligence"]
        row = self.db.execute("SELECT * FROM network_environments WHERE id=?", (ident,)).fetchone()
        if row is None:
            self.db.execute(
                """INSERT INTO network_environments (id,name,model_version,mode,configuration,seed,state,
                state_since,created_at,rng,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (ident, settings["environment"], config["intelligence_model"], config["mode"], canonical(settings),
                 settings["seed"], data["initial_state"], now, now,
                 canonical(random.Random(settings["seed"]).getstate()), now),
            )
            row = self.db.execute("SELECT * FROM network_environments WHERE id=?", (ident,)).fetchone()
        env = self.adapter.environment(ident, data, settings)
        env.state = row["state"]
        env.rng.setstate(intel.state_tuple(json.loads(row["rng"])))
        return row, env

    def _state(self, row, selected, now, sid, op, cause):
        previous = row["state"]
        changed = previous != selected
        if changed or op is None:
            recovered = intel.STATES.index(selected) < intel.STATES.index(previous)
            self.db.execute(
                """INSERT INTO network_state_events (environment_id, session_id, request_op, at, previous_state,
                network_state, cause, prior_state_duration_ms, recovered) VALUES (?,?,?,?,?,?,?,?,?)""",
                (row["id"], sid, op, now, previous, selected, cause,
                 now - row["state_since"] if changed else 0, recovered),
            )
            if changed:
                evidence = {"previous": previous, "network_state": selected, "cause": cause}
                self.alert("network_severe", now, evidence, env=row["id"], present=selected == "severe")
                self.alert("network_recovery", now, evidence, env=row["id"], present=recovered)
        if changed:
            self.db.execute("UPDATE network_environments SET state=?,state_since=? WHERE id=?",
                            (selected, now, row["id"]))

    @staticmethod
    def _script(config, row):
        sequence = config["sequence"]
        return sequence[min(row["state_sequence"], len(sequence) - 1)] if sequence else None

    def open(self, sid, config, now):
        data, _ = self.model(config["intelligence_model"])
        row, env = self._environment(config, data, now)
        settings = config["intelligence"]
        replay = config["profile"] == "recorded"
        forced = row["state"] if replay else self._script(settings, row)
        session = env.begin_session(mode="emulation" if config["mode"] == "realistic" else "diagnostic", state=forced)
        cause = "replay_session" if replay else "script_at_session" if forced else "markov_at_session"
        self._state(row, session.state, now, sid, None, cause)
        self.db.execute("""UPDATE network_environments SET rng=?,session_count=session_count+1,
                        state_sequence=state_sequence+1,updated_at=? WHERE id=?""",
                        (canonical(env.rng.getstate()), now, row["id"]))
        self.db.execute("INSERT INTO intelligence_sessions VALUES (?,?,?,?,?)",
                        (sid, row["id"], config["scenario_id"], row["session_count"] + 1, self.adapter.dump(session)))

    def plan(self, session, config, index, now, recording=None):
        sid = session["id"]
        data, _ = self.model(config["intelligence_model"])
        row, env = self._environment(config, data, now)
        settings = config["intelligence"]
        saved = self.db.execute("SELECT * FROM intelligence_sessions WHERE session_id=?", (sid,)).fetchone()
        mode = "emulation" if config["mode"] == "realistic" else "diagnostic"
        runtime = self.adapter.restore(data, settings, saved["rng_checkpoint"], mode)
        if runtime.index != index:
            raise RuntimeError("Stage 4C request checkpoint does not match the gateway operation.")
        sequence = row["request_count"] + 1
        deadline = (config["gateway_ms"] if index == 0 else config["application_ms"]) or None
        deadline_kind = DEADLINE_FAULTS[0 if index == 0 else 1]
        if recording is not None:
            plan = copy.deepcopy(recording)
            runtime.state = plan["scenario"]
            runtime.index += 1
            deadline = plan["infrastructure_deadline_ms"]
            self._state(row, runtime.state, now, sid, index, "recorded_request")
        else:
            if index and settings["transition_policy"] == "request":
                scripted = self._script(settings, row)
                runtime.state = scripted or env.rng.choices(
                    env.states, weights=settings["matrix"][env.states.index(row["state"])], k=1,
                )[0]
                self._state(row, runtime.state, now, sid, index,
                            "assumed_script_at_request" if scripted else "assumed_markov_at_request")
                self.db.execute("UPDATE network_environments SET state_sequence=state_sequence+1 WHERE id=?", (row["id"],))
            plan = runtime.next_request(deadline_ms=deadline)
            forced_fault = ((settings["temporary_first_request"] and sequence == 1)
                            or (settings["interruption_every"] and sequence % settings["interruption_every"] == 0))
            hazard = settings["states"][runtime.state]["interruption_probability_per_request"]
            plan.update(interruption_probability=hazard, scripted_interruption=bool(forced_fault),
                        infrastructure_deadline_ms=deadline)
            if forced_fault:
                plan.update(injected_interruption=True, scenario_termination_risk=1.0)
            expected = plan["deadline_miss_expected"]
            target = plan["target_delay_ms"]
            plan.update(target_ms=target, wait_ms=deadline if expected else math.ceil(target),
                        fault=deadline_kind if expected else "interrupted" if plan["injected_interruption"] else None)
        plan["termination_risk_scope"] = "conditional_per_request"
        plan["risk_explanation"] = (
            "Deterministic deadline miss at planned latency." if plan["deadline_miss_expected"] else
            "Scheduled interruption in this assumed scenario." if plan["scripted_interruption"] else
            "Configured interruption probability for this request under the selected simulated state."
        )
        ref = self.adapter.reference(data, plan["operation"])
        record = self.db.execute(
            """INSERT INTO infrastructure_requests(session_id,op,environment_id,scenario_id,model_version,
            session_sequence,network_request_sequence,random_seed,operation,network_state,reference_latency_ms,
            interruption_probability,infrastructure_deadline_ms,deadline_at,plan,started_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, index, row["id"], config["scenario_id"], config["intelligence_model"], saved["session_sequence"],
             sequence, row["seed"], plan["operation"], plan["scenario"], ref, plan["interruption_probability"],
             deadline, now + deadline if deadline else None, canonical(plan), now),
        ).lastrowid
        self.db.execute("UPDATE intelligence_sessions SET rng_checkpoint=? WHERE session_id=?",
                        (self.adapter.dump(runtime), sid))
        self.db.execute("UPDATE network_environments SET rng=?,request_count=?,updated_at=? WHERE id=?",
                        (canonical(env.rng.getstate()), sequence, now, row["id"]))
        if deadline:
            self.db.execute("INSERT INTO infrastructure_deadline_events VALUES (NULL,?,?,?,?,?,NULL,?)",
                            (record, now, "assessment", deadline, plan["deadline_miss_expected"], deadline_kind))
        self.alert("deadline_at_risk", now, {"deadline_ms": deadline, "target_ms": plan["target_ms"]},
                   env=row["id"], request=record, present=True if plan["deadline_miss_expected"] else None)
        self.alert("elevated_interruption_risk", now, {"assumed_probability": plan["interruption_probability"]},
                   env=row["id"], request=record,
                   present=plan["interruption_probability"] >= settings["alerts"]["interruption"])
        return plan

    def deadline(self, session):
        return self.db.execute(
            "SELECT deadline_at FROM infrastructure_requests WHERE session_id=? AND op=?",
            (session["id"], session["op"]),
        ).fetchone()

    def alert(self, kind, now, data, *, env=None, request=None, present):
        if present is None:
            return
        scope = env or "model"
        active = self.db.execute("SELECT id FROM infrastructure_alerts WHERE scope=? AND kind=? AND status='open'",
                                 (scope, kind)).fetchone()
        if present and active:
            self.db.execute("""UPDATE infrastructure_alerts SET last_seen_at=?,occurrences=occurrences+1,
                            request_id=?,data=? WHERE id=?""", (now, request, canonical(data), active["id"]))
        elif present:
            self.db.execute(
                """INSERT INTO infrastructure_alerts(scope,environment_id,request_id,kind,status,created_at,
                last_seen_at,data) VALUES (?,?,?,?,'open',?,?,?)""",
                (scope, env, request, kind, now, now, canonical(data)),
            )
        elif active:
            self.db.execute("UPDATE infrastructure_alerts SET status='resolved',resolved_at=? WHERE id=?",
                            (now, active["id"]))

    def observe(self, session, now, actual, result):
        sid = session["id"]
        row = self.db.execute(
            """SELECT r.*,s.rng_checkpoint,e.ewma,e.elevated_run,c.config
            FROM infrastructure_requests r JOIN intelligence_sessions s USING(session_id)
            JOIN network_environments e ON e.id=r.environment_id
            JOIN scenario_configurations c ON c.id=r.scenario_id WHERE r.session_id=? AND r.op=?""",
            (sid, session["op"]),
        ).fetchone()
        if row is None:
            return
        plan = json.loads(row["plan"])
        cfg = json.loads(row["config"])
        settings = cfg["intelligence"]
        thresholds = settings["alerts"]
        data, _ = self.model(row["model_version"])
        anomaly = local_degradation = level = None
        ewma, elevated = row["ewma"], row["elevated_run"]
        previous = intel.severity(ewma) if ewma is not None and self.adapter.available else None
        classification = "fault_or_incomplete_response"
        ref = row["reference_latency_ms"]
        ratio = actual / ref
        error = actual - plan["target_ms"]
        if result == "delivered" and self.adapter.available:
            runtime = self.adapter.restore(data, settings, row["rng_checkpoint"], cfg["mode"] if cfg["mode"] == "diagnostic" else "emulation")
            observed = runtime.observe(plan, actual_ms=actual)
            anomaly = observed["response_delay_anomaly"]
            local_degradation = observed["infrastructure_degradation"]
            alpha = data["ewma_alpha"]
            ewma = ratio if ewma is None else alpha * ratio + (1 - alpha) * ewma
            elevated = elevated + 1 if anomaly >= thresholds["elevated"] else 0
            health = intel.severity(ewma)
            level = "severe" if anomaly >= thresholds["severe"] else "elevated" if anomaly >= thresholds["elevated"] else "normal"
            if health >= thresholds["degradation"] and elevated >= 3:
                classification = "severe_degradation" if health >= thresholds["severe"] else "sustained_degradation"
            elif previous is not None and previous >= thresholds["degradation"] and health < previous and level == "normal":
                classification = "recovery"
            else:
                classification = "stable" if level == "normal" else "latency_spike"
            self.db.execute("UPDATE intelligence_sessions SET rng_checkpoint=? WHERE session_id=?",
                            (self.adapter.dump(runtime), sid))
            self.db.execute("UPDATE network_environments SET ewma=?,elevated_run=?,updated_at=? WHERE id=?",
                            (ewma, elevated, now, row["environment_id"]))
        elif result == "delivered":
            classification = "runtime_unavailable"
        health = intel.severity(ewma) if ewma is not None and self.adapter.available else None
        missed = result in DEADLINE_FAULTS
        explanation = (f"Observed delay is {ratio:.2f}× the provisional operation median. "
                       f"Scheduling difference from target is {error:+.1f} ms. Scores are heuristic severities."
                       if anomaly is not None else "Response delivered. Stage 4C runtime unavailable for scoring."
                       if result == "delivered" else
                       f"Elapsed until {result}; excluded from completed-latency severity and EWMA.")
        self.db.execute(
            """INSERT INTO intelligence_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (row["id"], now, actual, error, abs(actual - ref), ratio - 1, anomaly, local_degradation, health,
             ewma, level, classification, result, missed, explanation, "actual_application_runtime_observation; heuristic_indices"),
        )
        if row["infrastructure_deadline_ms"]:
            self.db.execute("INSERT INTO infrastructure_deadline_events VALUES (NULL,?,?,?,?,?,?,?)",
                            (row["id"], now, "outcome", row["infrastructure_deadline_ms"],
                             plan["deadline_miss_expected"], missed, result))
        security = self.adapter.security(data)
        self._save_security(row["model_version"], now, security, "live_handset", sid, row["id"])
        evidence = {"actual_ms": actual, "target_ms": plan["target_ms"], "anomaly": anomaly,
                    "degradation": health, "result": result, "expected_deadline_miss": plan["deadline_miss_expected"]}
        checks = {
            "elevated_response_delay": level == "elevated" if anomaly is not None else None,
            "severe_response_anomaly": level == "severe" if anomaly is not None else None,
            "sustained_degradation": ((classification in ("sustained_degradation", "severe_degradation"))
                                      if anomaly is not None else None),
            "deadline_exceeded": missed,
            "scheduling_overhead": (actual - plan["wait_ms"] >= thresholds["overhead_ms"]
                                    if result in ("delivered", *DEADLINE_FAULTS) else None),
            "unexpected_event_sequence": actual < plan["wait_ms"] if result == "delivered" else None,
            "missing_classifier_features": security["status"] == "insufficient_features",
        }
        for kind, present in checks.items():
            self.alert(kind, now, evidence, env=row["environment_id"], request=row["id"], present=present)
        active_risk = self.db.execute(
            """SELECT 1 FROM infrastructure_requests r LEFT JOIN intelligence_observations o ON o.request_id=r.id
            WHERE r.environment_id=? AND o.request_id IS NULL AND json_extract(r.plan,'$.deadline_miss_expected') LIMIT 1""",
            (row["environment_id"],),
        ).fetchone()
        if active_risk is None:
            self.alert("deadline_at_risk", now, {}, env=row["environment_id"], present=False)

    def _save_security(self, checksum, now, result, source, sid=None, request=None):
        self.db.execute(
            """INSERT INTO security_intelligence_results (session_id,request_id,model_version,at,status,source,
            feature_availability,scores,detail) VALUES (?,?,?,?,?,?,?,?,?)""",
            (sid, request, checksum, now, result["status"], source, canonical(result["feature_availability"]),
             canonical(result["scores"]), canonical(result)),
        )

    def synthetic(self, spec, now):
        if not self.adapter.available:
            raise ValueError("Stage 4C runtime is unavailable.")
        if spec.get("source") != "synthetic_fixture":
            raise ValueError("Only explicitly labelled synthetic diagnostic inputs are supported.")
        checksum = self.active()
        data, _ = self.model(checksum)
        result = self.adapter.security(data, spec.get("delay_ms"), spec.get("signal"),
                                       spec.get("unexpected"), fixture=True)
        self._save_security(checksum, now, result, "synthetic_fixture")
        return result

    def recorded(self, sid):
        return {row["op"]: json.loads(row["plan"]) for row in self.db.execute(
            "SELECT op,plan FROM infrastructure_requests WHERE session_id=? ORDER BY op", (sid,)
        )}
