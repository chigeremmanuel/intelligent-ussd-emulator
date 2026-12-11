# Original Stage 5B test execution (before directory refactor)

The final automated run executed **42 tests**. All passed, with zero failures or skips. The requirements matrix maps **50 acceptance conditions** to executed assertions. All 50 passed, with zero failed, skipped or blocked conditions. Several conditions share automated test cases. The matrix includes the 19 Stage 5A regressions.

| Evidence | Result |
| --- | --- |
| Original models | Exact Stage 4A artifact bytes preserved and the Stage 4C reference checksum and trace values verified. |
| Automated scheduling and deadlines | Real HTTP exercised the fixed protocol, Stage 4A reference flow, Stage 4C planned/actual flow, enforced connection deadline and concurrent independent handset connections. |
| Concurrency and restart | Virtual-clock tests advanced 12 sessions in a shared network. The SQLite checkpoint tests continued both a pending operation and a seeded state sequence after restart. |
| Authorization and export | Verified access control for diagnostics and model import, advisory-only scoring, no raw PIN or authentication secret in events, idempotence, pending settlement after disconnection, both export generations and ZIP integrity. |
| Existing database upgrade | Migrated a copy of the earlier Stage 5A QA database. Verified unchanged values across 2 sessions, 36 events, 7 operations, 8 fictional accounts, 1 payment, 2 ledger entries and 2 invitations. |
| Browser UI | The live console displayed empty states, all seven charts when observations arrived, a severe-to-normal recovery, conditional request risk, live security abstention with a separately scored synthetic fixture, and an enforced deadline alert. A 390 px viewport had no root-level horizontal overflow. |
| Practical handset | A separate browser run dialed from an empty field, made a 1,500 RWF transfer, redialed, returned a 23,500 RWF balance, and displayed the same reference in recent transfers. Automated cases verified wallet isolation, PIN checks and pending funds. |

## Measured browser operations

The browser recovery run completed a fictional 1,500 RWF transfer while the network moved from severe to degraded to normal. These are server-measured elapsed times from the browser run.

| Operation | Simulated state | Target | Actual |
| --- | --- | ---: | ---: |
| Establishment | Severe | 6,560 ms | 6,563 ms |
| Reply 1 | Severe | 2,960 ms | 2,972 ms |
| Reply 2 | Degraded | 1,160 ms | 1,172 ms |
| Reply 3 | Normal | 530 ms | 539 ms |
| Reply 4 | Normal | 530 ms | 555 ms |
| Reply 5 | Normal | 560 ms | 568 ms |

A second browser run targeted 1,640 ms at establishment, hit its configured 700 ms connection cutoff, and recorded a connection-deadline result at 723 ms. Scheduler polling explains the local observation difference, and the handset never received the menu. All records in the browser sample are labeled developer tests and use fictional accounts.

- [Recorded test log](original-stage5b/unittest.log)
- [Machine-readable execution result](original-stage5b/test-summary.json)
- [50-condition traceability matrix](original-stage5b/intelligence_integration_tests.csv)
- [Observed browser telemetry](browser-observations.json)
- [Sample consolidated export from the browser run](browser-runtime-exports.zip)
