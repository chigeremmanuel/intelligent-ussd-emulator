"""Additive Stage 5B schema. These tables can be installed on an existing Stage 5A DB."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS model_versions (
    checksum TEXT PRIMARY KEY, profile TEXT NOT NULL, metadata TEXT NOT NULL, imported_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS intelligence_settings (
    name TEXT PRIMARY KEY, value TEXT NOT NULL, changed_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS model_version_events (
    id INTEGER PRIMARY KEY, checksum TEXT NOT NULL REFERENCES model_versions(checksum),
    action TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS scenario_configurations (
    id TEXT PRIMARY KEY, environment_id TEXT NOT NULL, model_version TEXT NOT NULL REFERENCES model_versions(checksum),
    mode TEXT NOT NULL, preset TEXT NOT NULL, config TEXT NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS network_environments (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, model_version TEXT NOT NULL REFERENCES model_versions(checksum),
    mode TEXT NOT NULL, configuration TEXT NOT NULL, seed INTEGER NOT NULL,
    state TEXT NOT NULL, state_since INTEGER NOT NULL, created_at INTEGER NOT NULL,
    rng TEXT NOT NULL, session_count INTEGER NOT NULL DEFAULT 0,
    request_count INTEGER NOT NULL DEFAULT 0, state_sequence INTEGER NOT NULL DEFAULT 0,
    ewma REAL, elevated_run INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS intelligence_sessions (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id), environment_id TEXT NOT NULL REFERENCES network_environments(id),
    scenario_id TEXT NOT NULL REFERENCES scenario_configurations(id), session_sequence INTEGER NOT NULL,
    rng_checkpoint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS network_state_events (
    id INTEGER PRIMARY KEY, environment_id TEXT NOT NULL REFERENCES network_environments(id),
    session_id TEXT REFERENCES sessions(id), request_op INTEGER,
    at INTEGER NOT NULL, previous_state TEXT, network_state TEXT NOT NULL,
    cause TEXT NOT NULL, prior_state_duration_ms INTEGER NOT NULL, recovered INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS network_state_env ON network_state_events(environment_id,id);
CREATE TABLE IF NOT EXISTS infrastructure_requests (
    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), op INTEGER NOT NULL,
    environment_id TEXT NOT NULL REFERENCES network_environments(id),
    scenario_id TEXT NOT NULL REFERENCES scenario_configurations(id), model_version TEXT NOT NULL REFERENCES model_versions(checksum),
    session_sequence INTEGER NOT NULL, network_request_sequence INTEGER NOT NULL, random_seed INTEGER NOT NULL,
    operation TEXT NOT NULL, network_state TEXT NOT NULL, reference_latency_ms REAL NOT NULL,
    interruption_probability REAL NOT NULL, infrastructure_deadline_ms REAL, deadline_at REAL,
    plan TEXT NOT NULL, started_at INTEGER NOT NULL, UNIQUE(session_id,op)
);
CREATE INDEX IF NOT EXISTS infrastructure_requests_env ON infrastructure_requests(environment_id,id);
CREATE TABLE IF NOT EXISTS intelligence_observations (
    request_id INTEGER PRIMARY KEY REFERENCES infrastructure_requests(id),
    at INTEGER NOT NULL, actual_delay_ms INTEGER NOT NULL, timing_error_ms REAL NOT NULL,
    absolute_latency_deviation_ms REAL NOT NULL, relative_latency_deviation REAL NOT NULL,
    anomaly_score REAL, session_degradation_score REAL, infrastructure_degradation_score REAL,
    ewma_ratio REAL, severity TEXT, classification TEXT NOT NULL, result TEXT NOT NULL,
    actual_deadline_missed INTEGER NOT NULL, explanation TEXT NOT NULL, provenance TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS infrastructure_alerts (
    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, environment_id TEXT REFERENCES network_environments(id),
    request_id INTEGER REFERENCES infrastructure_requests(id), kind TEXT NOT NULL, status TEXT NOT NULL,
    created_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL, resolved_at INTEGER,
    occurrences INTEGER NOT NULL DEFAULT 1, data TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS open_intelligence_alert ON infrastructure_alerts(scope,kind) WHERE status='open';
CREATE TABLE IF NOT EXISTS security_intelligence_results (
    id INTEGER PRIMARY KEY, session_id TEXT REFERENCES sessions(id), request_id INTEGER REFERENCES infrastructure_requests(id),
    model_version TEXT NOT NULL REFERENCES model_versions(checksum), at INTEGER NOT NULL,
    status TEXT NOT NULL, source TEXT NOT NULL, feature_availability TEXT NOT NULL, scores TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS infrastructure_deadline_events (
    id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES infrastructure_requests(id),
    at INTEGER NOT NULL, kind TEXT NOT NULL, deadline_ms REAL NOT NULL, expected INTEGER NOT NULL,
    missed INTEGER, result TEXT NOT NULL
);
"""
