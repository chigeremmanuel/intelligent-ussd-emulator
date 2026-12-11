# Stage 5B architecture and integration

```mermaid
flowchart LR
    Handset --> Gateway
    Gateway --> Study[Controlled protocol or legacy profile]
    Gateway --> Adapter[Stage 4C adapter]
    Adapter --> Environment[Persistent network and session checkpoints]
    Adapter --> Scheduler
    Study --> Scheduler
    Scheduler --> Bank[Fictional bank and ledger]
    Scheduler --> Observation[Stage 4C observe and telemetry]
    Bank --> Database[(SQLite)]
    Environment --> Database
    Observation --> Database
    Database --> Console[Authenticated live console and exports]
```

## Boundaries and data flow

| Component | Location | Responsibility |
| --- | --- | --- |
| Participant handset | `frontend/pages/index.html`, `frontend/scripts/handset.js`, `frontend/locales/` | Dial, read the menu, render acknowledgement, entry and cancellation. |
| HTTP and authentication | `backend/ussd/__main__.py` | Loopback server, origin validation, role-gated model and telemetry interfaces, ZIP/CSV/JSON exports. |
| Gateway and scheduler | `backend/ussd/engine.py` | Session and revision validation, due operations, deadlines, rendering and user inactivity, research assignment, replay and drills. The server worker checks due times without sleeping inside an execution transaction. |
| Stage 4A | `backend/ussd/model.py`, `backend/ussd/artifacts/stage1_4/` | Preserve the original distribution files and use the source latency profile for legacy scenarios. The reconstructed Stage 5A profile remains as fallback when the bundled Stage 4A reference file is absent. |
| Stage 4C | `backend/ussd/intelligence.py`, `backend/ussd/network.py`, `backend/ussd/artifacts/stage4c/` | Validate and store model data, use the portable runtime, create request plans, checkpoint network state, assess deadlines, score completed responses and publish alerts. |
| Banking | `backend/ussd/bank.py` | Five-prompt workflow, dummy PIN verification, fictional balances, payment authorization and atomic ledger postings. |
| Data and console | `backend/ussd/store.py`, `backend/ussd/intelligence_schema.py`, `backend/ussd/telemetry.py`, `frontend/scripts/intelligence-console.js` | Additive database schema, read models, published statistics, visualization and exports. |

The frontend is physically separated from the backend and communicates with it over the existing same-origin HTTP API. The server maps public asset URLs to an explicit allowlist in the frontend tree; Python source, model artifacts and the database are not static assets.

## Reviewed model contract

The supplied Stage 4C runtime is shipped unchanged. The adapter reviewed and uses these callable interfaces.

```python
environment = NetworkEnvironment(profile_path, seed=42)
session = environment.begin_session(mode="emulation", state=None)
plan = session.next_request(deadline_ms=5000)
indicators = session.observe(plan, actual_ms=measured_elapsed)
scores = session.synthetic_scores(delay_ms, signal_flag, unexpected_flag)
```

The profile’s operation names have historical `_s` suffixes. Its numeric trace and reference values are milliseconds. Stage 4A explicitly declares `ms`. The adapter validates six-operation ordering, finite positive trace values, reference statistics against the trace, bounded parameters and ordered three-state transitions with rows summing to one. It validates synthetic features and coefficients before use and verifies that traces equal the bundled Stage 4A data when the importer claims its checksum. The application preserves the original profile bytes and hashes the loaded payload. Synthetic evaluation reports are linked only to the shipped Stage 4C checksum. Imported profiles may activate a new version without inheriting the old evaluation results.

| Artifact | Original SHA-256 |
| --- | --- |
| Stage 1–4 archive | `bf7e33165c6f0c22339708360a426d6334b7387f03e9e010ff4cc2794d8f281d` |
| Stage 4A latency profile | `7c7fa482c316ff6641546fbe4fc875aa60c3ea782baf171e8352288b0b2af5ff` |
| Stage 4C archive | `834a96be65598153dbda8bfe3a6822bfc2c6a714037a42a7a15b089b289db97f` |
| Stage 4C intelligence profile | `68e22759190ff049d22fef94b7186b61fd9681c4595947f3d256a116a20b058e` |
| Stage 4C portable runtime | `0a4d170564daa2d3b0f2985578cbeed3894582bb3048711a80ff4f6c178b72f9` |

## Execution and persistence

- Dial and reply validation precede model advancement. A dial receipt and prompt revision guard retries, duplicate requests and stale operations. In one transaction the gateway writes the plan, due time and new RNG checkpoint. The target is the Stage 4C end-to-end response budget. Stage 4A is never sampled again for an intelligent operation. Stage 4C tags additional commands beyond the six positions as supplementary empirical menu sampling. Legacy Stage 4A replay preserves its explicit exhaustion rule.
- A simulated network is keyed by name, mode, model checksum, seed and immutable network settings. A configuration version additionally covers session, deadline, payment and monitoring settings. The in-memory network object is restored from its authoritative SQLite checkpoint under the engine lock. Network RNG and participant session RNG are separate. Accepted requests alone consume intelligence plans. Reopening the database restores the sequence and already scheduled work.
- Automatic Markov transitions are chosen by the vendor at dial. Optional request-level transitions change the selected state between accepted operations under the same lock. Named scripts and fixed-fault schedules are tagged as application assumptions. A captured replay uses its own environment and reuses the recorded target, effective wait, state and injected fault. Actual elapsed time, manual inputs, and settlement timing can differ during replay.
- The scheduler enforces a connection deadline at establishment and an application deadline on subsequent operations. Equality counts as a miss. An actual deadline may be missed because of application scheduling even when the target was predicted to fit. The overall cap and acknowledged user-response deadline are separate. Other outcomes include network interruption, payment failure and voluntary cancellation.
- Observed milliseconds are measured from the server’s monotonic clock anchored to UTC. Each operator-selected limit applies once. The browser acknowledgement starts the human clock after rendering. A prompt closed or hidden before acknowledgement does not start the controlled inactivity window. In-process monotonic anchors protect timing from wall-clock changes. A restart reconstructs the anchor using system UTC. A wall-clock correction during downtime can affect overdue timing.
- The vendor scores completed responses. Anomaly uses the relevant operation median. The application applies the same supplied EWMA alpha and severity transform globally per environment across completed replies. Faults, cancellations and deadline misses remain elapsed-to-outcome telemetry and are excluded from successful-response EWMA. Delta from scheduled wait supports local scheduling-overhead alerts.
- A valid PIN in Stage 4C can authorize a transfer when its infrastructure plan clears modeled transport conditions. Authorization and ledger settlement are separate rows and stages. Before authorization, an injected interruption or predicted infrastructure failure leaves no transfer. Once the bank has accepted authorization, the separate payment worker may complete settlement after cancellation, handset expiry, a late delivery deadline or restart. Pending outcomes and reversals use assumed scenario timing. The controlled and legacy modes use the existing payment behavior.

## Read APIs and exports

The console calls authenticated `GET /api/researcher/intelligence` with an optional `environment` query parameter. Subroutes `network`, `history`, `observations`, `alerts`, `configuration`, `models`, `performance` and `security` expose parts of the same measured snapshot. The console uses authenticated `POST /api/researcher/intelligence/import` for Stage 4C JSON and `POST /api/researcher/intelligence/synthetic` for diagnostics. Invite and replay flows use the existing `POST /api/researcher/invite` route. Invalid JSON or parameters fail with a readable API error.

The interactive handset at `/live` uses `POST /api/live/dial`. The existing invitation and practice handset uses `POST /api/dial`. The gateway keeps active live, practice and invited sessions in separate scopes and admits ordinary live dials to a server-configured normal Stage 4C network. The live wallet balance is derived from posted fictional sender ledger entries across that device’s live dials. The authorization guard also accounts for pending funds. Balance and recent-transfer menus require the same dummy PIN as transfers. Diagnostic replay may display the source menu and never uses the source device’s wallet.

Download named CSV/JSON exports under `/api/researcher/export/` or the complete `consolidated.zip`. The new tables cover environments, state events, request plans, completed or failed observations, deadlines, alerts, scenarios, model versions and security feature checks. Request records carry model and scenario identity, linked trial where applicable, timing, risk scope, separate session and transaction statuses, and the UTC timestamp. Existing session and event timestamps use epoch milliseconds. The new event-style CSVs also include ISO UTC where applicable. Recorded security results contain feature availability and advisory scores. Credentials, raw PIN values, private RNG checkpoints and raw invalid handset entries are excluded from these exports.

Recent performance cards use up to 150 of the environment’s newest requests. Exports summarize the full retained dataset. Response success and interruption use the number of delivered or infrastructure-faulted requests as their denominators. Deadline frequency uses requests with an infrastructure deadline in that group. Cancellations and overall or user timeouts have separate reasons. The p90 requires 10 successful observations and p95 requires 20. Empty ratios have no percentage. Alert deduplication tracks first occurrence, latest evidence, count and resolution time by environment and alert type.
