# AI Log

## Tools and key prompts

- **Tools:** Claude was used for planning and review; Copilot was used for implementation. Repository views, pytest, saved `out/*.json` reports, and `git` status/log commands were used for verification.
- **Key prompts:**
  1. "Diagnose T0 only: map each incident symptom to evidence and stop before code fixes."
  2. "Compare baseline and final JSON reports across seeds and add only the failing regression tests needed for each fix."
  3. "Implement atomic claims, dial-time revalidation, vendor pacing, PII-safe logging, and bounded shutdown as separate reviewable changes."
  4. "Write the final report and known limitations from commit 4a602cd evidence without claiming deterministic campaign safety."

## 2026-11-28 - T0 diagnosis

- **Prompt/output:** Read `AGENTS.md`, `TASK.md`, and `TASKLIST.md`; complete
  Phase 0 task T0 only: map incident symptoms to code and infrastructure evidence,
  and stop without code fixes.
- **Tools:** repository views/searches, `python -m sim.run_campaign --json out/before.json`,
  and Git status/log checks.
- **Changed:** Added the baseline and root-cause/evidence map to
  `docs/DIAGNOSIS.md`; added baseline metrics to `docs/RESULTS.md`; recorded
  caller-time and region assumptions in `docs/ASSUMPTIONS.md`.
- **Rejected:** No runtime or infrastructure change, as T0 is diagnosis-only.
- **AI wrong/incomplete caught:** The initial baseline does not reproduce the
  19:20/19:41 incident with the default scenario, because it stops dialing at
  17:45:55. The conc120 baseline was therefore used as evidence that queued work
  can continue across 19:00 and that the compliance implementation accepts
  19:xx.

## 2026-11-28 - T0 corrections

- **Prompt/output:** Correct the diagnosis evidence and capacity interpretation;
  isolate duplicate causes with one scheduler; spot-check the specified code and
  infrastructure lines.
- **Tools:** Read the saved scenario JSON reports and source, then ran
  `python -m sim.run_campaign --replicas 1 --json out/before_replicas1.json
  --log out/before_replicas1.log`.
- **Changed:** Replaced the baseline metrics with a scenario table and corrected
  `dials_after_ptp` labeling. Recorded that duplicates persist with one
  scheduler, distinguished channel capacity from the vendor rate ceiling,
  added CDR-based interpretation of over-cap counts, and cited SQS timeout,
  plaintext configuration, wildcard IAM, RDS encryption/backups, and Fargate
  shutdown evidence.
- **AI wrong/incomplete caught:** The original diagnosis incorrectly said more
  concurrency only helps below the vendor cap and conflated a default rerun's
  metrics with the saved default report. The 120-channel run nearly doubles
  hour-8 dials (795 to 1,633) and the mock's call durations support a
  channel-limited 40-channel estimate; however, the 120 run also has 9,090
  429s. The corrected write-up keeps both default reports because the
  real-time simulator varies materially between runs.

## 2026-11-28 - T1 slot leaks and worker cleanup

- **Prompt/output:** Implement T1 with the chosen per-call timeout plus
  `finally` cleanup. The user chose this over lease-only and both-now; lease
  expiry remains for T2.
- **Tools:** Read dispatcher/store/clock/config context, add a hung-call pytest
  regression, run the original test to show failure, patch the dispatcher/store,
  run the full suite, and run seed 1, seed 2, 3-replica, and 5%-hang simulations.
- **Changed:** Added timeout handling and conditional borrower reset plus slot
  release in `finally`; marked T1 complete; recorded candidate fixes and T1
  assumptions/results; saved `out/after_t1_*` reports.
- **Rejected:** No multi-pod atomic lease implementation in T1; that belongs
  to T2. No scheduler or compliance fixes in T1.
- **AI wrong/incomplete caught:** The hang timeout diagnosis was not complete
  until a regression test showed `TimeoutError` escaping before cleanup on the
  original code. The test passed after `finally` release.

## 2026-11-28 - T2 atomic scheduler lease claim

- **Prompt/output:** Implement T2 using a conditional `UPDATE` lease with
  owner and expiry, because the owner selected the cross-pod-safe option over
  `SKIP LOCKED` and dispatcher-only dedupe.
- **Tools:** Added concurrent-scheduler and wrong-owner pytest regressions,
  ran them on the original code to confirm the duplicate claim failed, patched
  Store/Scheduler/Dispatcher, ran the full suite, and ran seed 1, seed 2,
  3-replica, and 5%-hang simulations.
- **Changed:** Added `claim_due`, `claim_is_current`, claim owner/lease columns,
  `QueueItem.owner`, dispatcher ownership verification, expired-lease reclaim,
  and removal of the 429 ownerless requeue bypass. Recorded candidate fixes,
  assumptions, diagnosis, and result evidence.
- **Rejected:** No in-process lock and no dispatcher-only deduplication.
- **AI wrong/incomplete caught:** The first T2 implementation left expired
  `in_progress` leases unreclaimable because `claim_due` selected only
  `pending` rows. The focused lease-reclaim test caught this and the SQL
  predicate was corrected to admit expired in-progress rows. Remaining
  duplicate CDRs in the runs are now attributed to later PTP/dial validation
  work rather than repeated scheduler claims.

## Where the AI was wrong or incomplete

1. **T0 wrong baseline numbers:** The T0 diagnosis initially used 2,152 dials and 52 429s, instead of the saved baseline values of 2,160 dials and 370 429s. This was caught by comparing the table with `out/before_default.json` and `out/before.json`.
2. **T0 wrong concurrency interpretation:** The AI claimed concurrency helps only below the vendor cap, but at 40 channels the channels bind throughput. This was caught from the dials/hour table and the 40-channel occupancy estimate.
3. **T2 overstated duplicate reduction:** T2 was reported as "duplicates dropped substantially" although the JSON still showed 20 to 79 duplicates across runs. This was caught by opening the scenario JSONs instead of relying on the summary.
4. **T6 regressed duplicate/PTP behavior:** T6 removed the pre-dial lease/PTP/cooldown check; re-running seed 1 caught duplicates rising from 35 to 211, so the missing validation was restored.
5. **Late-dial fix regressed the window:** A follow-up late-dial fix changed out-of-window dials from 1 to 2 and was reverted rather than retained.

## 2026-11-28 - T2 duplicate follow-up

- **Prompt/output:** Investigate the remaining duplicate CDRs, compare lease
  and retry timing, show CDR/attempt evidence, add fixes, rerun seed 1, seed 2,
  3 replicas, and 5% hangs, then stop.
- **Tools:** pytest, CDR ledger tracing, Store attempt snapshots, and four
  campaign simulations.
- **Changed:** Renewed valid claims beyond dial timeout, replaced immediate
  429 reclaim with linear retry backoff, and added a shared 600-second
  `last_dial_started_at` claim guard.
- **Rejected:** No edit to `pacer/telephony.py` or `sim/report.py`.
- **AI wrong/incomplete caught:** The initial T2 summary overstated that
  remaining duplicates were primarily PTP revalidation. CDR/attempt tracing
  identified equal timeout/lease boundaries and immediate 429 reclaims as
  separate T2 defects. Those are now guarded in code and tests.

## 2026-11-28 - T3 borrower revalidation before dial

- **Prompt/output:** Implement T3 to re-check live borrower state right before
  dialing, skip PTP/done/capped/wrong-lease/recent-dial rows, and keep PTP
  independent of the 10-minute cooldown.
- **Tools:** Added PTP, cooldown, done/capped pytest regressions; ran them on
  original code to show PTP and cooldown failures; patched Store and Dispatcher;
  ran the full pytest suite and four required campaign scenarios.
- **Changed:** Added a shared store pre-dial transaction in
  `pacer/store.py`, called it after lease renewal in
  `pacer/dispatcher.py`, closed PTP/done/capped rows, and added T3
  diagnosis/decision/result/assumption evidence.
- **Rejected:** No edits to `pacer/telephony.py` or `sim/report.py`. No
  calling-window change, which remains T4.
- **AI wrong/incomplete caught:** The first red-test implementation used a
  recording telephony return value of `None`, so the original-code PTP and
  cooldown assertions were obscured by an `AttributeError` after dialing.
  Switching the test double to `CallResult("no_answer", 5)` produced two clean
  behavioral failures: the PTP and cooldown tests each observed a dial.

## 2026-11-28 - T4 dial-time calling window

- **Prompt/output:** Implement T4 to check the exact IST calling window at
  dispatch, reschedule out-of-window work to 08:00 the next day, and verify
  with seed 1, seed 2, 3 replicas, 5% hangs, and concurrency 120.
- **Tools:** Added compliance and dispatcher pytest coverage, ran the original
  implementation to confirm missing boundary behavior, patched compliance,
  dispatcher, and store, ran the full suite, and saved five T4 simulation JSONs.
- **Changed:** Added exact timezone-aware `[08:00, 19:00)` logic, next-day
  rescheduling, attempt/attempt-row rollback for a late dispatch race, and
  T4 diagnosis/result/decision/assumption records.
- **Rejected:** No edit to `pacer/telephony.py` or `sim/report.py`; no
  attempt-accounting or rate-limit fix, which remain later tasks.
- **AI wrong/incomplete caught:** The first implementation checked the window
  before vendor invocation but did not account for vendor API round-trip delay,
  and several T4 runs still showed CDRs after 19:00. A 1-second dispatch
  allowance at the final vendor-call boundary eliminated those CDRs in seed,
  replica, hang, and concurrency-120 runs.

## 2026-11-28 - T5 attempt accounting

- **Prompt/output:** Count an attempt only for a vendor-placed call. Roll back
  or avoid counting on 429 and dispatcher-owned errors; keep timeout/hang
  accounting when the vendor CDR proves placement and compare DB attempts
  with CDR count per borrower.
- **Tools:** Added pytest regressions for 429, own error, success, and hang;
  confirmed 429 and own-error tests failed on the original implementation,
  patched the dispatcher, ran all 23 pytest tests, and ran seed 1, seed 2,
  3-replica, and 5%-hang simulations.
- **Changed:** Attempt increment/attempt-row/dial-start recording moved to
  placed-call outcomes. 429 and generic dispatcher exceptions no longer create
  attempt state. Added T5 diagnosis, decision, assumption, and result records.
- **Rejected:** No edit to `pacer/telephony.py` or `sim/report.py`; no global
  rate limiter or PII logging fix, which remain later tasks.
- **AI wrong/incomplete caught:** The first review considered `TelephonyError`
  to be entirely unplaced. The vendor mock defines it as a call placed but
  carrier-failed, with a CDR already appended, so T5 now counts it while
  excluding `RateLimited` (429) and generic own exceptions.

## 2026-11-28 - T6 global rate limiter

- **Prompt/output:** Compare 2–3 cross-pod limiter designs, recommend one, and
  implement it so vendor 429s are near zero without collapsing throughput.
  The user selected a shared DB paced-slot design, 2.2-second spacing, lease
  and calling-window rechecks after waits, and no refund for unused permits.
- **Tools:** Added concurrency and wait-boundary regression tests; confirmed
  the concurrent-dispatch regression failed on the original code. Ran the
  complete pytest suite, then only the authorized seed-1 default and
  concurrency-120 simulations.
- **Changed:** Added a singleton shared limiter row, atomic reservation with
  borrower/claim checks, local-slot release during waits, and owner-conditional
  cleanup. Documented design options, assumptions, diagnosis, and results.
  The final suite passes 28 tests.
- **Results:** Concurrency 120: 14,498 dials / 1 429 versus 16,560 / 31,547
  before T6. Seed-1 default: 5,969 / 0 versus the prior 11,446 / 1,102; two
  repeats produced 4,698 and 4,906 dials. The default-throughput regression
  remains unresolved and is explicitly recorded rather than attributed
  without evidence. Seed 2, replicas, and hang-rate were not run after the
  user's restriction.
- **AI wrong/incomplete caught:** The first post-change seed-1 simulation had
  one CDR at 19:00:02.2 despite zero 429s. The 1-second calling-window margin
  was insufficient under simulated scheduling jitter. A focused test failed
  with that margin; increasing it to five seconds made the test pass, and the
  final authorized reports show zero out-of-window CDRs.
- **Rejected:** No edit to `pacer/telephony.py` or `sim/report.py`; no
  unapproved scenario runs.

## 2026-11-28 - T7 PII-safe logging

- **Prompt/output:** Remove PII from dispatcher and other pacer logs, add a
  redaction safety net for 10-digit phone numbers and INR amounts, and verify
  dial logs contain neither borrower name nor phone.
- **Tools:** Inspected current logging call sites and the saved T6 seed-1
  report; added focused redaction and dispatch-log tests; confirmed the
  redaction test failed on the original logging setup; implemented the
  handler filter/exception formatter and removed unsafe vendor exception
  details; reran the focused tests.
- **Changed:** `logging_utils.py` now redacts phone-number sequences and INR
  amounts from log messages and formatted exceptions. Dispatcher errors no
  longer log vendor exception bodies or traceback details. Added diagnosis,
  decisions, and the historical-log assumption.
- **Results:** Both focused T7 tests pass. Seed-1 simulator verification is
  deferred during T7 and completed once after T8; combined results are
  recorded in `docs/RESULTS.md`.
- **AI wrong/incomplete caught:** The first dispatch-log test used `caplog`,
  but the preceding logging test installed a non-propagating `pacer` logger,
  hiding records from pytest capture. Replacing it with an isolated handler
  made the assertion independent of logger setup order.

## 2026-11-28 - T8 graceful drain and health check

- **Prompt/output:** Handle SIGTERM/SIGINT, stop new claims/dequeues, drain
  active calls for a configurable 660 seconds, release queued leases, and
  expose meaningful ECS health.
- **Tools:** Added T8 regression tests first and confirmed failures against
  the original entrypoint; implemented signal handling, worker/scheduler
  drain, lease release, heartbeat health endpoint, ECS health probe, and
  Fargate stop-time adjustment; focused T8 tests pass.
- **Changed:** `main.py` coordinates signal-driven shutdown and serves
  `/health`; dispatcher workers return unstarted queue items during a stop,
  active calls are allowed to finish, and `scheduler.py` wakes promptly on
  stop. ECS now probes the endpoint and requests its maximum 120-second
  stop timeout. Updated diagnosis, decisions, assumptions, and task status.
- **Results:** The full suite passes (33 tests). The one post-change seed-1
  run placed 6,125 dials and recorded
  `log_lines_with_phone_numbers = 0`, 0 vendor 429s, 0 out-of-window dials,
  and 0 attempts burned without a CDR. It also reports 211 duplicate dials,
  57 dials after PTP, and 165 in-progress rows at the simulation snapshot;
  those are not T7/T8 fixes, and the CLI does not exercise `main.py` shutdown.
  The dedicated SIGTERM test confirms call completion and queued-lease release.
- **AI wrong/incomplete caught:** The first T8 test run is intentionally
  red on the missing signal/drain/health APIs. The application drain can
  honor 660 seconds, but Fargate cannot; the 120-second forced-stop ceiling
  is explicitly retained as an unresolved production limitation.

## 2026-11-28 - Post-slot dial revalidation follow-up

- **Prompt/output:** Identify whether T6, T7, or T8 caused the duplicate and
  post-PTP regression; recheck lease, PTP, and cooldown after slot waiting;
  test first and run seed 1 only.
- **Tools:** Compared saved seed-1 reports and commit diffs; added three
  state-change tests and confirmed they failed on the current code; added
  post-slot store validation and a post-query calling-window check; reran
  the focused tests and one seed-1 simulation.
- **Changed:** `Dispatcher.handle()` now revalidates the live lease, PTP,
  attempt cap, and cooldown immediately before calling the vendor. It also
  rechecks the calling window after that async database read. Added findings
  and metrics to diagnosis/results.
- **Results:** T4's saved run was 0 duplicates / 0 post-PTP; T5 was 35 / 5;
  T6 was 152 / 31; the follow-up run was 80 / 16, with 0 out-of-window
  dials and 11 vendor 429s. The focused three-state tests and final-window
  test pass. No other seed or scenario was run.
- **AI wrong/incomplete caught:** The first boundary-test setup used a
  highly accelerated clock, so the earlier T4 guard rejected the call before
  the intended delayed final validation. Lowering the clock speed and
  asserting that validation itself finished after 19:00 produced a true
  failing-first regression test.

## 2026-11-28 - Incident report

- **Prompt/output:** Write the repository root [REPORT.md](REPORT.md) from
  the incident brief, diagnosis/decision/result/infra/assumption docs, git
  history, and saved baseline/final JSON files. No code or simulator reruns.
- **Tools:** Read the required docs and final/baseline JSON reports, inspect
  recent commits and worktree status, and replace only report documentation.
- **Changed:** Added the requested RCA, claims, decisions, before/after
  table, infrastructure, way-forward, and known-limitations sections.
- **Rejected:** No code changes, no infrastructure deployment, no AWS calls,
  and no new campaign simulations.
- **AI wrong/incomplete caught:** Initial report assembly treated the
  missing concurrency-80 baseline as comparable; there is no saved
  `before_conc80.json`, so the report now labels concurrency 80 as final-only
  rather than inventing a before value.

## 2026-11-28 - Preventing overlapping borrower dials
- **Prompt/tools/change/evidence:** Add a failing concurrent-worker test first (observed 2 dials), atomically reserve in-flight call timestamps and persist attempt/PTP outcomes with lease release; 38 tests pass, seed 1 and 3 replicas report 0 duplicates / 0 post-PTP; review caught and corrected a `False`/`None` window-reschedule mismatch, while one late seed-1 dial and one replicas-3 burned attempt remain.

## 2026-11-28 - Infra incident interactions
- **Prompt/tools/change:** Add the requested Section 6 subsection using `docs/INFRA.md` and `infra/main.tf`; recorded incident-era causes separately from current Terraform mitigations, with no tests run for this documentation-only update.

## 2026-11-28 - Final report and AI log
- **Prompt/output:** Update only `REPORT.md` and `AI_LOG.md` with final commit 4a602cd seed-1 numbers, the exact validation statement, five infrastructure interactions, concise known limitations, tools/prompts, and the real AI error cases.
- **Tools:** Read the existing report/log, commit metadata, and `out/after_overlap_seed1.json`; no simulator or infrastructure commands were run.
- **Changed:** Added the commit 4a602cd seed-1 metrics, exact Terraform/Docker statement, five Section 6 interactions, honest known limitations, and a compact tools/prompts/error log.
- **Rejected:** No code or simulation changes.