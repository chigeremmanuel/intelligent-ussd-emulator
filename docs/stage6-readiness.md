# Stage 6 readiness and scientific assumptions

**Build decision.** Ready for local integration validation and supervised technical piloting. Participant recruitment still requires fluent Kinyarwanda review and completion of the study’s participant procedures. Operator-specific conclusions and deployment claims await Stage 4B.

| Area | Present evidence | Remaining validation |
| --- | --- | --- |
| Controlled protocol | Automated checks cover fixed 1,500 ms, 30/45/60-second boundaries, render acknowledgement and formal record filtering. | Verify on the actual study device and browser. Check the elapsed-time offset between rendering and server acknowledgement across the intended workstation setup. |
| Intelligent execution | Actual browser and HTTP runs exercise applied delay, measured scheduler overhead, timed deadline termination and persistent recovery. The virtual clock covers boundary cases, restart and incident replay. | Run the Stage 6 protocol against the intended hardware and participant workload. Measure scheduler drift, concurrency limits and recovery behavior over the planned study duration. |
| Banking and research data | Transaction tests cover PIN validation, duplicate prevention, balanced ledger postings, pending payment, reversal and post-disconnect settlement. A copy of the earlier Stage 5A QA database migrated with unchanged existing rows. | Freeze analysis cohorts, backup and recovery procedures, data retention, reviewer access and reporting conventions for the study. |
| Empirical lineage | The supplied Stage 4C profile matches the exact bundled Stage 4A source profile by SHA-256 and trace. Five complete Ghana sessions are marked provisional. | Source-check the Ghana transcription, collect an independent campaign, verify matching operation semantics, and evaluate/recalibrate against held-out real USSD measurements. |
| Classifier applicability | The security module records unavailable live features. The reviewed runtime runs explicit synthetic diagnostic fixtures with disclosed features. | Obtain compatible independently measured inputs and outcomes before claiming external classifier validity. |
| Language and handset | The Stage 5A handset and task structure are preserved. The English handset completed a Stage 5B browser run. | Have a fluent Kinyarwanda reviewer check the wording, including the new post-authorization disconnect message, and pilot both language paths on the intended device. |
| Deployment | Loopback HTTP, per-device session ownership, researcher authentication and isolated fictional funds were verified locally. | A multi-host service would need its own design and load validation. The delivered SQLite scheduler is intended for one service process per database. |

## Assumptions register

| Input or indicator | Classification | Interpretation |
| --- | --- | --- |
| Five six-operation Ghana traces | Provisional reference measurements | Thirty end-to-end observations across five successful sessions. Independent validation was not performed. Component decomposition, failed real sessions and reliable tails are unavailable. |
| Stage 4C operation plans | Statistical model plus assumed scenario | Whole-trace sampling preserves observed ordering. The vendor’s supplementary command sampling is based on pooled menu latencies. Both use the same total response budget once. |
| Transition matrix, state multipliers, 0.1%/1%/5% interruption | Engineering assumptions | The matrix and defaults come from Stage 4C. Overrides and recovery scripts specify simulations. Conditional interruption values are per request. They provide no observed rate for an entire session, an operator or an attack. |
| Expected deadline miss | Deterministic scenario assessment | A target reaching or crossing the configured infrastructure cutoff gives conditional risk 1 for that request. An observed miss can also result from local scheduling overhead. |
| Response anomaly and degradation | Heuristic severity indices | Anomaly compares actual successful delay with the provisional operation median. Degradation applies the supplied 0.30 alpha to the network response-ratio stream by default. Elevated/severe thresholds of 25/70, degradation threshold of 45 with three elevated responses, and overhead threshold of 100 ms are monitoring choices. A score of 80/100 does not represent a probability. |
| Security and repeated termination | Synthetic-trained contemporaneous classifiers | The held-out synthetic security ROC-AUC was 0.8857 for the portable model and 0.8978 for the challenger. Repeated-termination ROC-AUC was 0.7786/0.7951. Its portable model recalled 40 of 374 positive cases at the reported threshold, about 10.7%. These benchmarks support exploratory diagnostics only. |
| Banking timeout candidate | Disabled synthetic benchmark | Test ROC-AUC was 0.5006. It has no influence on session termination or banking behavior. |
| Simulated payment, interruption cadence and recovery scenarios | Engineering assumptions | The emulator supplies reproducible fictional outcomes. It has no integration with payment rails, carrier signaling or real accounts. |
| Server observed waits and rendered-prompt replies | Actual application and participant observations | Successful latency and elapsed-to-fault are different measures. Browser transport, polling, render acknowledgement and worker scheduling introduce local timing offsets. A developer-test handset run is never a formal human study record. |

## Proposed Stage 6 checks

1. Retest all 30/45/60-second conditions on the target workstation. Compare observed response and deadline behavior around each boundary, including an inactive browser tab and a restarted scheduler.
2. Run the same seeded normal, degraded, interruption and recovery scenarios on each intended workstation. Report sample counts, measurement method, target/observed distributions, interruptions, deadline outcomes and observed scheduler overhead.
3. Reconcile payment references and balances from completed, failed, late, canceled and pending scenarios. Confirm repeat submissions and browser reloads do not alter the ledger unexpectedly.
4. Confirm each exported study trial uses the assigned treatment, approved language and task, and isolate practice, pilot, diagnostic, developer and drill data. Check missing render acknowledgements and repeated attempts before analysis.
5. Keep source verification, independent network validation and prospective security validation as separate study work. Retain version and checksum for every tested model.
