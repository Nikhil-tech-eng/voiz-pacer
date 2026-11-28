# AI Log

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