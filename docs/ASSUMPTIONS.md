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