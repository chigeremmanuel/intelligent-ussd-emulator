# Luma Relay · Stage 5B + registered study dashboard

Local USSD mobile-money infrastructure research emulator for Group 8 at Carnegie Mellon University Africa. The Stage 5B upgrade connects the reviewed Stage 4C runtime to the existing handset, server-side gateway, fictional ledger and researcher console. It also includes the original Stage 1–4 and Stage 4C archives.

## Install and run

Extract the application ZIP and open a terminal in the directory containing this README. Use Python 3.11 or later. No external packages, build step, cloud service or network access are required.

```powershell
python -B -m backend.ussd
```

Open the [live handset](http://127.0.0.1:8765/live) to dial yourself. On Windows, double-click `start-live-handset.cmd` to start the server and open the handset. You can also add `--open` to the terminal command. The [researcher console](http://127.0.0.1:8765/researcher) uses the password printed at startup. To set a stable password, provide `USSD_RESEARCHER_PASSWORD` in the launching environment with at least 12 characters. Use the same hostname and port throughout the browser session. The service binds to loopback and is intended for one server process per database on a local study workstation. Use a separate database for each isolated study environment or workstation.

The default database is `data/ussd.sqlite3`. Use `--db PATH` to select a different file and `--port PORT` to change the port. To upgrade existing Stage 5A data, stop Stage 5A, make a backup, and point Stage 5B at the existing database or a copy. Startup installs additive tables and preserves the existing session, event, payment and ledger records. Back up a stopped database together with any SQLite sidecar files still present. Stop the server with Ctrl+C.

## Registered participant study (new)

Open the researcher console, then **Study statistics**. Create a one-use participant registration link only after the study protocol, consent materials, and translations have been approved. The participant link opens `/register`, collects categorical age, prior USSD experience, language and consent acknowledgement, and assigns three counterbalanced tasks. The registered-study dashboard separates human research data from other sessions and reports correct task completion, timing distributions, experience/age comparisons, rolling averages, errors, questionnaire ratings, and separate security drill observations. The original operational dashboard and model artifacts remain available. See [registered-study.md](docs/registered-study.md) for definitions, privacy, protocol decisions, setup, limitations, and seven new export datasets.

For an approved pilot/rehearsal use a separate database (`--db data/rehearsal.sqlite3`); do not mix test records with formal study data. No human records are bundled. The database is created on startup.

## Project layout

- `backend/ussd/`: HTTP server, session engine, banking, network intelligence, telemetry, database and bundled research model artifacts.
- `frontend/pages/`: handset and researcher console HTML.
- `frontend/scripts/`: handset, researcher and intelligence JavaScript.
- `frontend/styles/`: shared CSS.
- `frontend/locales/`: English and Kinyarwanda interface strings.
- `tests/`: regression and HTTP tests.
- `security/`: isolated security-drill QA, observation reconciliation, and study protocol.
- `verification/`: test runner and evidence.
- `docs/`: architecture and research readiness.
- `data/`: local runtime database, generated on startup (not bundled).

The backend serves the frontend on the same local origin; no separate frontend build or server is required. Public URLs and API contracts remain unchanged. Run commands from the extracted project root.

## Handset task

Dial `*123#` and press **Call**. Enter each reply using the keypad, the editable field or a keyboard. Press **Send** after each entry.

| Prompt | Entry |
| --- | --- |
| Main menu | `1` |
| Recipient | `0000000123` |
| Amount | `1500` RWF |
| Review | `1` to confirm, `2` to change the recipient or amount |
| Dummy PIN | `2468` |

The receiver, accounts, reference, funds and credentials are fictional. Each controlled attempt starts with the same 25,000 RWF balance. The handset includes correction, cancellation and expiration. Language is chosen or assigned before dialing and fixed on the first dial under a researcher invitation.

The live handset opens a persistent fictional wallet for that browser, starting at 25,000 RWF. Dial again and reply with `2` to check the balance or `3` to see the last three transfers. Both options prompt for the dummy PIN. Completed transfers affect the wallet on subsequent dials. Pending funds are reserved until settlement. This persists across server restarts with the same browser origin and database. The live handset uses the Stage 4C stable normal scenario and a 45-second inactivity timeout. Its records carry the `live` purpose. Researcher invitations and the controlled practice handset retain their own menus and per-attempt balances.

## Researcher workflow

1. Open **Research controls** and create a handset link. Assign a purpose, a pseudonymous participant code, language and response timeout as needed. Links are claimed by the first browser that dials with them. Redialing makes a separate attempt under the same trial ID and configuration.
2. For formal participant work, select **Controlled research** and **Participant study**. Choose 30, 45 or 60 seconds. Balanced allocation shuffles conditions in blocks of three at link creation. The transfer task is fixed. Use explicit assignments when the protocol calls for a particular condition order across trials. Unused links and repeated attempts must be accounted for when analyzing treatment counts.
3. For infrastructure testing, select **Infrastructure emulation**, the **Stage 4C intelligent network** profile and a scenario. Use **Pilot**, **Demonstration**, or **Developer test** to identify the run. Use the same network name, seed and configuration to share simulated network conditions across invitations. Change the name to start an independent sequence with the same settings.
4. Complete the handset task and watch **Network intelligence**. The console polls automatically. Use the network selector to inspect another environment. Expand state history, requests and alerts as needed. The existing live event log shows session, prompt and payment events.
5. To repeat infrastructure timings, inspect a closed attempt and select **Replay trace**. A diagnostic invitation can also force a state or show the handset countdown. The ordinary handset has no intelligence controls.
6. To measure unattended exposure, create an **Unattended-session drill** link. Inspect a handset waiting for input, select **Mark unattended** when the observer sees the user step away, and select **Mark return** on their return. Reply, cancellation or timeout also closes the interval. Drill markers record the prompt and remaining exposure window. Drill data are outside the formal study counters.
7. Export any dataset from **Handset sessions**, or select **Export ZIP** for the consolidated research and intelligence files. Export records retain mode, purpose, immutable configuration, and trial or session identifiers where available.

Bare handset practice uses the controlled 30-second protocol and is excluded from formal study counts. Controlled research always uses 1,500 ms, the assigned inactivity timeout, a standard valid payment outcome and no overall cap, countdown or injected fault. Stage 4C runs in emulation and diagnostic profiles. The Stage 5A reference, stress and demonstration profiles remain selectable.

## Stage 4C scenarios

All state dynamics, probability settings, multipliers, schedules, caps and recovery patterns in this table are scenario assumptions. The delay basis comes from the supplied provisional traces.

| Scenario | Behavior |
| --- | --- |
| Automatic Markov network | Applies the supplied transition matrix once per dial. The chosen state persists across requests by default. |
| Stable normal, persistent degraded, severe | Applies the corresponding 1×, 2× or 4× state and the supplied assumed fault probability. |
| Gradually degrading | Advances from normal through degraded to severe across accepted requests. |
| Temporary interruption | Interrupts the first accepted request in that environment, then recovers on redial. |
| Intermittent connectivity | Uses the degraded state with an additional interruption every fifth accepted request. |
| Recovery from severe | Steps through severe, severe, degraded, normal, then remains normal. |
| Connection deadline | Uses a 700 ms connection deadline by default. |
| Application deadline | Uses a 200 ms application deadline by default. |
| Custom | Offers a transition matrix, optional within-session Markov updates, latency and fault overrides, a fault cadence and alert thresholds. |

Within-session state updates are an explicit extension selected under **Transition timing**. Forced state selection is restricted to diagnostic invitations. A zero infrastructure limit disables that limit. Gateway establishment and per-reply application deadlines are separate from the user’s 30/45/60-second response window. For a transfer that reached authorized state before a handset disconnect, inspect the payment record before retrying.

## Models, diagnostics and validation

**Provisional infrastructure intelligence — internally evaluated, independent real-world validation pending.**

The bundled Stage 4C profile contains five provisional Ghana traces and uses the checksum of the original supplied Stage 4A JSON. The console shows the exact active checksum, version history, synthetic evaluation and missing-artifact status. Use **Models and security → Validate and activate** to replace the profile for new invitations. Import accepts Stage 4C JSON data. Existing trial links and recordings retain their original settings and model. The vendored, reviewed Python runtime ships with the app.

Live classifier inference abstains because the handset lacks compatible radio and independently observed unexpected-response flags. **Run a synthetic diagnostic** accepts explicitly synthetic inputs and shows advisory scores with feature contributions. The scores describe synthetic contemporaneous co-occurrence. Neither the repeated-termination model nor the disabled banking timeout model controls a payment, deadline or network policy.

```powershell
python -B verification/run_checks.py
```

The check runner executes Stage 5A regression, Stage 5B virtual-clock, and real-time HTTP cases. It writes per-requirement results and execution evidence in `verification/`.

- [Architecture and model integration](docs/architecture.md)
- [Stage 6 readiness and scientific assumptions](docs/stage6-readiness.md)
- [Test execution report](verification/test-report.md)
- [Requirements-to-test traceability matrix](verification/intelligence_integration_tests.csv)

- [Frontend/backend separation and verification](docs/codebase-organization.md)

## Security drill tools

Unattended-session drill invitations use a dedicated handset page that withholds the practice task details from the observer. This is a research-interface measure for fictional local tests, not protection for a real banking or carrier service. The isolated backend runner and optional observer-data workflow are documented in [security/README.md](security/README.md). Use a separate database and output directory from participant studies.
