# AI Log

## Tools used

- Claude: planning, reviewing diagnosis and fixes, and drafting prompts.
- GitHub Copilot agent: implementation, tests, and simulator runs.

## Key prompts

1. Diagnose first: read `INCIDENT.md` and the repo, map every symptom to root cause, `file:line`, and evidence, with no edits.
2. T1: choose per-call timeout plus `finally` cleanup over lease-only, because lease-only does not free the in-process slot.
3. T2: choose a conditional `UPDATE` lease claim over `SELECT FOR UPDATE SKIP LOCKED` or dispatcher dedupe; it works on SQLite and Postgres and provides crash recovery.
4. T6: choose shared DB paced slots with 2.2-second spacing over a rolling-window log or a central limiter.
5. Time-boxed fix: block overlapping dials per borrower in the same transaction that reserves the vendor slot.

## Where the AI was wrong or incomplete

a. T0 diagnosis had wrong baseline numbers: 2152 dials / 52 429s instead of the saved 2160 / 370, and `"PTP calls"` was really `dials_after_ptp`. Caught by comparing the table with my own `out/*.json` files. Fixed by regenerating the table from those files.

b. T0 claimed more concurrency only helps below the vendor cap. The dials/hour table shows channels bind at 40 and the vendor cap only binds near 120. Caught by computing dials per minute. Corrected in the diagnosis.

c. T0's wrong-claims list included things nobody said. Caught by re-reading `INCIDENT.md`. Replaced with the GLM latency and `"health checks green"` claims.

d. T2 was reported as `"duplicates dropped substantially"` while 20-79 remained. Caught by opening the JSON instead of trusting the summary. Led to the 30-minute backoff change and the later overlap fix.

e. T6 removed the pre-dial lease/PTP/cooldown check, and duplicates rose from 35 to 211. Caught by re-running seed 1 and comparing with the T5 report. Fixed by revalidating after the slot wait.

f. A late-dial fix made out-of-window dials worse, from 1 to 2, and was reverted. Caught by the seed 1 simulator. Documented as a known limitation.

g. The infra first pass left `RDS backup_retention_period = 0` and an SQS visibility timeout equal to the lease at 660 seconds. Caught by reading the Terraform lines. Fixed to 14 and 900.

## How I verified AI output

- Re-ran the simulator and compared against saved baselines in `out/`.
- Opened the JSON files and checked the reported metrics.
- Checked that each regression test failed before the fix.

## 2026-11-28: cutoff/release follow-up

- Prompt: add an 18:55 IST dial cutoff, release queued work at close, and verify seed 2 and concurrency 120 sequentially without tests.
- Output: seed 2 reported 0 out-of-window dials, 0 stuck, 0 duplicates, 0 post-PTP, 6474 dials, and 45 vendor 429s. Concurrency 120 reported 0, 38, 0, 0, 7685, and 575 respectively.
- Compared with saved `out/final_s2.json` and `out/final_conc120.json`, 429s rose from 17 to 45 and 383 to 575; concurrency-120 dials fell from 11721 to 7685. Source changes and the overwritten `out/before.json` were restored; the requested verification JSONs and approved two-line diagnosis were retained.
- The first implementation still produced starts after 18:55 at concurrency 120; caught by checking `latest_dial` after each run. The later guard removed out-of-window starts in both runs but did not satisfy the no-regression condition.

## 2026-11-28: README guide

- Prompt: make a proper README for the VOIZ Pacer repository.
- Output: rewrote `README.md` with setup instructions for Windows/macOS/Linux, simulator and test commands, CLI defaults, service/container usage, architecture context, repository map, and safety boundaries.
- No implementation changes or tests were needed; verified command defaults against the CLI and service entrypoint.
