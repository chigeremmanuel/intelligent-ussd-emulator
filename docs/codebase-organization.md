# Stage 5B codebase organization

## Scope

This is a directory and server-path refactor, not a change to the scientific model, participant protocol, banking rules, database schema or API contract. The original dependency-free Python server remains the single local entry point; the frontend is not separately deployed. No additional dependencies are required.

## Boundaries

- `backend/ussd/`: server, gateway, transaction logic, network and intelligence adapters, telemetry and SQLite persistence. `artifacts/` contains the original model and evidence files; `profiles/` contains the reference configuration.
- `frontend/pages/`: handset and researcher HTML; `scripts/`: browser JavaScript; `styles/`: CSS; `locales/`: translation JSON.
- `tests/`: automated unit, integration and HTTP checks; `verification/`: current test output and prior Stage 5B evidence; `docs/`: architecture and research documentation.
- `data/`: runtime-only SQLite data, not included in this distribution.

The frontend uses the existing same-origin API and asset URLs. A server-side allowlist maps public asset names to files under `frontend/`. Python modules and model files are not served as static assets. The new launch command is `python -B -m backend.ussd` from the project root. The Windows launcher was updated accordingly. Run `python -B verification/run_checks.py` to reproduce the automated tests.

## Verification

The refactored package passed 43/43 automated tests and 50/50 existing acceptance conditions on Python 3.13.5 (Linux). The additional HTTP test verifies all public HTML, JS, CSS and locale URLs byte-for-byte, and denies requests for non-public backend source, profile and database paths. All 24 bundled model artifact files and all 8 frontend source files match the original archive byte-for-byte. Only the server asset resolution and telemetry evidence path were changed in existing backend Python modules. Test imports and reference paths were updated. Original test evidence is preserved in `verification/original-stage5b/`; original browser evidence has not been rerun in this refactor.

## Remaining review

This refactor does not establish production security, real-network empirical validity or human-research readiness. Stage 6 remains necessary for browser/device testing, security review, load testing and experimental protocol validation. Stage 4B empirical calibration is still outstanding.
