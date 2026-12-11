# Local USSD security-drill tools

These tools exercise the emulator's fictional, controlled USSD flow on the local backend. They are software and research-interface checks, not a carrier security assessment, real-payment test, human-subject study approval, or production-hardening package. Do not use real credentials, personal data, or participant databases.

## Backend QA

Run the planned drill schedule against a separate database and output directory:

```powershell
python -B -m security.run --output data/security-run-001
```

The runner creates a SQLite database, CSV observations/results, a summary, and an offline HTML report in that directory. Use a new output directory for each run; existing databases are not overwritten. `--fast` selects a virtual clock for deterministic software QA only and must not be interpreted as measured timing evidence:

```powershell
python -B -m security.run --output data/security-qa-001 --fast
```

The bundled `evidence/proposed_trial_schedule.csv` is a planned 90-trial schedule, not recorded human or handset evidence. The backend runner measures server-side deadlines and state only. It reports handset visibility as unobserved, uses fictional credentials, and verifies that security scenarios do not create payments. Its expiry tolerance is an engineering check, not a carrier standard or security threshold.

## Security handset and observer records

Create a controlled **Unattended-session drill** invitation in the researcher console. Its link opens `/security-handset`, which omits the standard task card and its displayed transaction details. The normal practice and participant-study handsets are unchanged. This separation is intended to keep setup details away from an observer; it does not provide confidentiality against access to the application, browser state, or source.

To generate a blank physical-observation template:

```powershell
python -B -m security.handset_observations prepare --output data/security-observations.csv
```

Only collect observations under an approved protocol, using a distinct local drill database. Reconcile submitted records against that database and the planned schedule:

```powershell
python -B -m security.handset_observations reconcile --db data/security-handset.sqlite3 --observations data/security-observations.csv --output data/security-reconciled-001 --sample-tolerance-ms 1000
```

Choose the timing tolerance with the study team; `1000` ms is an example, not a recommended or validated criterion. The reconciler preserves invalid rows and reports linkage and timing issues. Backend expiry is not evidence that content disappeared from a handset, and an empty template does not count as an observation.

## Optional desktop DOM check

`security.browser_check` is an optional Playwright/Chromium check for a local desktop browser. Install Playwright and its permitted Chromium browser separately before running it:

```powershell
python -B -m security.browser_check --output data/security-browser-001
```

It records DOM visibility only; it is not a physical-device, human-observer, or carrier test. Browser/network policy may prevent loopback navigation. A failed launch or navigation produces no handset evidence.

Run the focused extension tests with:

```powershell
python -B -m unittest discover -s tests -p test_security_extension.py -v
```
