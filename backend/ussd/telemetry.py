"""Read models for the live researcher console and research exports."""

import csv
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path

from .intelligence import PRESETS, STATES, STATUS

TEST_REPORT = Path(__file__).resolve().parents[2] / "verification" / "intelligence_integration_tests.csv"
JSON_FIELDS = {"data", "detail", "feature_availability", "scores", "configuration", "config", "metadata", "plan"}

REQUESTS = """
SELECT r.id AS request_id,r.session_id,r.op,r.environment_id,r.scenario_id,r.model_version,
       s.subject AS participant_id,substr(s.invitation,1,16) AS trial_id,s.purpose,
       c.mode AS operating_mode,json_extract(c.config,'$.version') AS scenario_version,
       r.session_sequence,r.network_request_sequence,r.random_seed,r.operation,r.network_state,
       r.reference_latency_ms,r.interruption_probability,r.infrastructure_deadline_ms,r.deadline_at,
       r.started_at,
       json_extract(r.plan,'$.target_delay_ms') AS target_delay_ms,
       json_extract(r.plan,'$.wait_ms') AS scheduled_delay_ms,
       json_extract(r.plan,'$.scenario_termination_risk') AS session_termination_risk,
       json_extract(r.plan,'$.termination_risk_scope') AS termination_risk_scope,
       json_extract(r.plan,'$.injected_interruption') AS injected_interruption,
       json_extract(r.plan,'$.scripted_interruption') AS scripted_interruption,
       json_extract(r.plan,'$.deadline_miss_expected') AS deadline_miss_expected,
       json_extract(r.plan,'$.risk_explanation') AS risk_explanation,
       json_extract(r.plan,'$.provenance') AS provenance,
       o.at AS observed_at,o.actual_delay_ms,o.timing_error_ms,o.absolute_latency_deviation_ms,
       o.relative_latency_deviation,o.anomaly_score AS response_delay_anomaly_score,
       o.session_degradation_score,o.infrastructure_degradation_score,o.ewma_ratio,o.severity,o.classification,
       o.result,o.actual_deadline_missed,o.explanation,o.provenance AS observation_provenance,
       s.phase AS session_status,s.outcome AS session_outcome,p.status AS transaction_status
FROM infrastructure_requests r
JOIN sessions s ON s.id=r.session_id
JOIN scenario_configurations c ON c.id=r.scenario_id
LEFT JOIN intelligence_observations o ON o.request_id=r.id
LEFT JOIN payments p ON p.session_id=r.session_id
"""

QUERIES = {
    "network_state_history": "SELECT * FROM network_state_events ORDER BY id",
    "infrastructure_alerts": "SELECT * FROM infrastructure_alerts ORDER BY id",
    "security_intelligence_results": "SELECT * FROM security_intelligence_results ORDER BY id",
    "infrastructure_deadline_events": """SELECT d.*,r.session_id,r.environment_id,r.operation,r.model_version
                                        FROM infrastructure_deadline_events d
                                        JOIN infrastructure_requests r ON r.id=d.request_id ORDER BY d.id""",
    "network_scenario_results": """SELECT l.session_id,l.environment_id,l.scenario_id,l.session_sequence,
       s.subject AS participant_id,substr(s.invitation,1,16) AS trial_id,s.purpose,s.started_at,s.ended_at,
       s.outcome,p.status AS transaction_status,c.preset,c.mode,c.model_version,s.seed,c.config
       FROM intelligence_sessions l JOIN sessions s ON s.id=l.session_id
       JOIN scenario_configurations c ON c.id=l.scenario_id LEFT JOIN payments p ON p.session_id=s.id
       ORDER BY s.started_at,l.session_id""",
}
EXPORTS = (*QUERIES, "infrastructure_requests", "intelligence_observations", "model_provenance",
           "intelligence_configuration", "runtime_performance_summary", "intelligence_integration_tests")
PERFORMANCE_FIELDS = (
    "environment_id", "operation_group", "requests_planned", "requests_observed", "responses_delivered",
    "interruption_count", "deadline_assessed", "deadline_miss_count", "success_rate", "interruption_rate",
    "deadline_miss_rate", "abnormal_responses", "abnormal_response_rate", "latency_n", "average_ms", "median_ms",
    "p90_ms", "p95_ms", "population_sd_ms",
)


def utc(value):
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def percentile(values, probability):
    position = (len(values) - 1) * probability
    lower = int(position)
    return values[lower] + (values[math.ceil(position)] - values[lower]) * (position - lower)


def latency(delays):
    values = sorted(delays)
    n = len(values)
    return {
        "latency_n": n, "average_ms": statistics.mean(values) if n else None,
        "median_ms": statistics.median(values) if n else None,
        "p90_ms": percentile(values, .9) if n >= 10 else None,
        "p95_ms": percentile(values, .95) if n >= 20 else None,
        "population_sd_ms": statistics.pstdev(values) if n > 1 else None,
    }


def summarize(rows):
    delivered = [row["actual_delay_ms"] for row in rows if row["result"] == "delivered"]
    observed = [row for row in rows if row["observed_at"] is not None]
    denominator = [row for row in observed if row["result"] in
                   ("delivered", "interrupted", "connection_deadline", "application_deadline")]
    assessed = [row for row in denominator if row["infrastructure_deadline_ms"] is not None]
    interrupted = sum(row["result"] == "interrupted" for row in denominator)
    missed = sum(bool(row["actual_deadline_missed"]) for row in assessed)
    abnormal = sum(row["severity"] in ("elevated", "severe") for row in observed)
    return {
        "requests_planned": len(rows), "requests_observed": len(observed),
        "reliability_denominator": len(denominator), "responses_delivered": len(delivered),
        "interruption_count": interrupted, "deadline_assessed": len(assessed), "deadline_miss_count": missed,
        "success_rate": len(delivered) / len(denominator) if denominator else None,
        "interruption_rate": interrupted / len(denominator) if denominator else None,
        "deadline_miss_rate": missed / len(assessed) if assessed else None,
        "abnormal_responses": abnormal, "abnormal_response_rate": abnormal / len(delivered) if delivered else None,
        **latency(delivered),
    }


class Telemetry:
    def __init__(self, db, network):
        self.db, self.network = db, network

    def models(self):
        versions = self.db.execute("SELECT checksum,metadata,imported_at FROM model_versions ORDER BY imported_at DESC").fetchall()
        active = self.network.active()
        missing = [dict(row) for row in self.db.execute(
            "SELECT created_at,data FROM infrastructure_alerts WHERE kind='model_unavailable' AND status='open'",
        )]
        available = active is not None and self.network.adapter.available
        return {"available": available, "active": active,
                "active_metadata": self.network.model(active)[1] if active else None,
                "versions": [{**json.loads(row["metadata"]), "imported_at": row["imported_at"]}
                             for row in versions],
                "events": [dict(row) for row in self.db.execute("SELECT * FROM model_version_events ORDER BY id DESC")],
                "missing": missing, "status": STATUS if available else "Stage 4C intelligence model unavailable."}

    def configurations(self):
        return self.db.execute("SELECT * FROM scenario_configurations ORDER BY created_at DESC,id").fetchall()

    def requests(self, environment=None, cap=None):
        sql = REQUESTS
        if environment:
            sql += " WHERE r.environment_id=?"
        sql += " ORDER BY r.id DESC"
        if cap:
            sql += f" LIMIT {cap:d}"
        return self.db.execute(sql, (environment,) if environment else ())

    def snapshot(self, now, environment=None):
        networks = [dict(row) for row in self.db.execute(
            """SELECT e.id,e.name,e.model_version,e.mode,e.configuration,e.seed,e.state,e.state_since,
            e.session_count,e.request_count,e.updated_at FROM network_environments e
            ORDER BY e.updated_at DESC,e.id LIMIT 100""",
        )]
        current = next((row for row in networks if row["id"] == environment), None)
        if current is None and not environment and networks:
            current = networks[0]
        key = current["id"] if current else None
        requests = [dict(row) for row in self.requests(key, cap=150)] if key else []
        summaries = {
            "all": summarize(requests),
            "establishment": summarize([row for row in requests if row["op"] == 0]),
            "menu": summarize([row for row in requests if row["op"] > 0]),
        }
        history, duration, terminations, recovery, active = [], {}, [], None, 0
        if key:
            history = [dict(row) for row in self.db.execute(
                "SELECT * FROM network_state_events WHERE environment_id=? ORDER BY id DESC LIMIT 50", (key,),
            )]
            duration = dict.fromkeys(STATES, 0)
            for row in self.db.execute(
                """SELECT previous_state,SUM(prior_state_duration_ms) FROM network_state_events
                WHERE environment_id=? GROUP BY previous_state""", (key,),
            ):
                duration[row[0]] = row[1]
            duration[current["state"]] += max(0, now - current["state_since"])
            recovery = dict(self.db.execute(
                """SELECT COALESCE(SUM(recovered),0) AS recoveries,
                COALESCE(SUM(previous_state!=network_state),0) AS transitions
                FROM network_state_events WHERE environment_id=?""", (key,),
            ).fetchone())
            terminations = [dict(row) for row in self.db.execute(
                """SELECT s.outcome, COUNT(*) AS count FROM sessions s JOIN intelligence_sessions i ON i.session_id=s.id
                WHERE i.environment_id=? AND s.outcome IS NOT NULL GROUP BY s.outcome ORDER BY count DESC""", (key,),
            )]
            active = self.db.execute(
                """SELECT COUNT(*) FROM sessions s JOIN intelligence_sessions i ON i.session_id=s.id
                   WHERE i.environment_id=? AND s.phase!='closed'""", (key,),
            ).fetchone()[0]
        alerts = [dict(row) for row in self.db.execute(
            """SELECT * FROM infrastructure_alerts WHERE environment_id=? OR environment_id IS NULL
               ORDER BY last_seen_at DESC,id DESC LIMIT 50""", (key,),
        )]
        security = [dict(row) for row in self.db.execute(
            """SELECT s.* FROM security_intelligence_results s JOIN infrastructure_requests r ON s.request_id=r.id
               WHERE r.environment_id=? ORDER BY s.id DESC LIMIT 8""", (key,),
        )]
        synthetic = self.db.execute(
            "SELECT * FROM security_intelligence_results WHERE source='synthetic_fixture' ORDER BY id DESC LIMIT 1",
        ).fetchone()
        options = [{"id": row["id"], "name": row["name"], "mode": row["mode"], "state": row["state"]}
                   for row in networks]
        scenarios = [{"id": row["id"], "model_version": row["model_version"], "preset": row["preset"],
                      "created_at": row["created_at"], "config": json.loads(row["config"])}
                     for row in self.configurations() if row["environment_id"] == key]
        return {"now": now, "models": self.models(), "presets": PRESETS, "environment": current,
                "environments": options, "network_state_history": history, "state_duration_ms": duration,
                "network_recovery": recovery, "active_sessions": active, "requests": requests,
                "performance": summaries, "termination_reasons": terminations, "alerts": alerts,
                "scenarios": scenarios, "security": security, "synthetic": dict(synthetic) if synthetic else None}

    def records(self, collection):
        if collection == "model_provenance":
            names = ("checksum", "metadata", "imported_at", "active")
            models = self.models()
            rows = [{"checksum": row["checksum"], "metadata": row, "imported_at": row["imported_at"],
                     "active": row["checksum"] == models["active"]} for row in models["versions"]]
            return list(names), rows
        if collection == "intelligence_configuration":
            names = ("id", "environment_id", "model_version", "mode", "preset", "config", "created_at")
            return list(names), [dict(row) for row in self.configurations()]
        if collection == "runtime_performance_summary":
            requests = [dict(row) for row in self.requests()]
            environments = sorted({row["environment_id"] for row in requests})
            rows = []
            for env in environments:
                for name, index in (("all", None), ("establishment", 0), ("menu", 1)):
                    subset = [row for row in requests if row["environment_id"] == env
                              and (index is None or int(row["op"] > 0) == index)]
                    rows.append({"environment_id": env, "operation_group": name, **summarize(subset)})
            return [*PERFORMANCE_FIELDS, "reliability_denominator"], rows
        if collection == "intelligence_integration_tests":
            if not TEST_REPORT.is_file():
                return ["requirement", "outcome", "check", "evidence"], []
            with TEST_REPORT.open(encoding="utf-8", newline="") as file:
                table = csv.DictReader(file)
                return table.fieldnames, list(table)
        if collection in ("infrastructure_requests", "intelligence_observations"):
            sql = REQUESTS
            if collection == "intelligence_observations":
                sql += " WHERE o.request_id IS NOT NULL"
            cursor = self.db.execute(sql + " ORDER BY r.id")
        else:
            cursor = self.db.execute(QUERIES[collection])
        fields = [field[0] for field in cursor.description]
        rows = [dict(row) for row in cursor]
        time_key = next((key for key in ("at", "observed_at", "started_at", "created_at") if key in fields), None)
        if time_key:
            fields.append("event_timestamp_utc")
            for row in rows:
                stamp = row[time_key]
                if stamp is None and "started_at" in row:
                    stamp = row["started_at"]
                row["event_timestamp_utc"] = utc(stamp) if stamp is not None else None
        return fields, rows
