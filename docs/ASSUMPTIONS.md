# Assumptions

## Baseline diagnosis

- "Calls after 19:00" is judged as a breach by call start time. A call starting
  at 18:58 and ending at 19:04 is not assumed to breach solely because it ends
  after 19:00. Confirm this interpretation with Lender A compliance.
- RBI-compliant storage in the target region is not established by the source
  data. The inspection assumes `ap-south-1` as the India region to confirm with
  lender compliance and legal/security.
- Untouched baseline metrics vary with seed and wall-clock timing. Seed and
  scenario JSON files are retained for comparison.
- The channel-capacity estimate is an idealized upper bound: it assumes all
  40 slots remain usable and uses the configured 600-second timeout for the
  mock's 2% hanging-call case. It is not a measured steady-state throughput
  guarantee; observed throughput also includes slot leaks, setup/DB overhead,
  scheduler timing, and the vendor's 30-start rolling limit.
- A task shutdown cannot wait for the full 600-second call timeout on Fargate.
  Safe handoff therefore depends on stopping claims and releasing/relinquishing
  work leases so another task can reclaim unstarted work, not only extending
  the task stop timeout.
- T7 redaction applies to newly emitted log records. It masks 10-digit number
  sequences and INR amounts but cannot detect arbitrary names or clean
  historical log files/exports; borrower names therefore must never be
  interpolated into log messages, and existing exports need separate
  retention/incident handling.
- T8's application drain defaults to 660 seconds, longer than the configured
  600-second dial timeout, and cancels/logs workers only if that deadline is
  exceeded. This is a bounded local-process behavior, not a guarantee under
  Fargate's 120-second maximum stop timeout; production must use task
  protection or a durable active-call handoff to avoid forced termination.
- T8 health is considered fresh when an in-process heartbeat (every 10
  seconds) or a successful dial is within 30 seconds, and all worker tasks
  remain alive. An idle campaign is healthy based on heartbeat rather than
  requiring a recent borrower call.
- The seed-1 campaign report is a simulator snapshot, not a shutdown test:
  `sim.run_campaign` does not use `main.serve()` or deliver SIGTERM. Its
  `in_progress` count must not be used to judge T8's lease-release path; the
  dedicated lifecycle test exercises that path.

## T1 assumptions

- A timed-out vendor call is handled as an incomplete call and resets the
  borrower to `pending` for later retry. This does not decide whether that
  timeout burns or counts an attempt; vendor/attempt accounting is handled in
  T5.
- `finally` cleanup is local recovery for T1. It is not claimed to survive a
  process crash or provide multi-pod ownership; T2 will add atomic lease-based
  claiming.

## T2 assumptions

- A 600-second claim lease is used so a dispatcher call may occupy the
  borrower for the configured vendor timeout. An expired lease is reclaimable
  by another scheduler only after `claim_until`.
- Scheduler ownership is a pod-name in the simulation. Production should use
  a stable pod/task identity plus a unique claim generation or attempt lease
  token, not an ephemeral in-process lock.
- The atomic update is a database operation, not a Python lock or in-memory
  queue-deduplication mechanism.

## T2 duplicate follow-up assumptions

- A 600-second claim is renewed to `dial_timeout_s + 60` immediately before
  dialing. The extra 60 seconds covers queue/timeout boundary timing.
- A 429 does not set or retain `last_dial_started_at`; only actual dispatch
  start, timeout, TelephonyError, or successful call result records a real
  dial start.
- The duplicate report window is a minimum 600-second no-redial guard. Retry
  policy remains a separate later scheduling decision.

## T3 assumptions

- A recorded PTP outcome is terminal: it blocks every later dial immediately,
  regardless of elapsed time since the first call or whether a 10-minute
  cooldown has expired.
- `status = "done"` and `attempts >= max_attempts_per_day` are terminal for
  dispatcher reuse. A PTP, done, or capped row is closed/released rather than
  redialed.
- The 600-second cooldown is measured from `last_dial_started_at`, shared in
  the DB, and is independent of PTP safety.

## T4 assumptions

- Calling-window compliance is judged by call START time. A call starting at
  18:58 and ending at 19:04 is not treated as a breach. This interpretation
  must be confirmed by Lender A compliance: it is an assumption, not a final
  regulatory determination.
- The dispatcher reserves a 5-second vendor API/dispatch allowance before
  invoking the mock vendor, because the mock records CDR start time only after
  a 150 ms API delay and simulation scheduling has additional timing jitter.
  A regression test reproduces a late CDR with a 1-second allowance. The
  5-second margin prevents a call admitted near 19:00 from becoming an
  out-of-window CDR. Production vendor latency should use a measured
  configuration value rather than this simulator assumption.
- The exact window is `[08:00:00, 19:00:00)` in Asia/Kolkata. A call at
  19:00:00 or later is out of window.
- For T4, work that arrives outside the window is released back to pending and
  rescheduled to 08:00 on the next calling day. It does not increment attempts
  or create a placed-call attempt row.

## T5 assumptions

- A vendor `429` is not a placed call and does not increment
  `borrowers.attempts` or create a `call_attempts` row.
- A timeout or hang is counted when the vendor ledger contains a CDR for the
  borrower. In the mock, CDR creation occurs after the 429 check and before
  hang sleep, so dispatcher timeout of a hung call remains a real attempt.
- `TelephonyError` is a vendor-side/carrier outcome after vendor placement in
  this mock, so it counts as an attempt. Generic exceptions from the
  dispatcher or local transport logic do not count.
- Store attempt count and attempt-row count are compared against vendor CDR
  count per borrower. Vendor CDRs are the audit source of truth.

## T6 assumptions

- Production pods must share one transactional database row for the start
  limiter. The SQLite simulator's `BEGIN IMMEDIATE` models serialization; a
  Postgres implementation must lock/update the same singleton row in a
  transaction. No process-local counter or lock provides the global limit.
- A 2.2-second reservation spacing is intentionally conservative against the
  vendor's rolling 30-starts-per-60-seconds rule. The reservation is consumed
  even if a process crashes or the vendor call is not ultimately sent; this
  trades some throughput for avoiding an unsafe permit refund.
- The limiter check is combined with borrower attempt, cooldown, and claim
  validation. The synthetic SQLite transaction has no simulated network
  round-trip delay; production DB latency must be measured and monitored.
- A 429 remains an unplaced call and follows the existing retry backoff.
  T6's success criterion is near-zero 429s in the authorized seed-1 default
  and concurrency-120 scenarios, not evidence for unrun seeds, replica
  counts, or hang-rate scenarios.