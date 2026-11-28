# INC-2411 Diagnosis

## Baseline evidence

The untouched campaign was run with `python -m sim.run_campaign --json out/before.json`.
The saved report is [out/before.json](../out/before.json).

Saved baseline reports (metrics are CDR-based except attempts, status, and PII
log lines):

| Report / scenario | Dials | 429s | Dups <10m | Dials after PTP | Stuck | Attempts burned w/o CDR | Borrowers >3 CDRs | Out of window | Hour-8 dials |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| [before_default.json](../out/before_default.json), default (seed 7, 2 schedulers) | 2160 | 370 | 142 | 223 | 40 | 184 | 193 | 0 | 795 |
| [before.json](../out/before.json), independent default rerun | 2152 | 52 | 106 | 282 | 40 | 44 | 252 | 0 | 637 |
| [before_seed2.json](../out/before_seed2.json), seed 2 | 2041 | 255 | 190 | 246 | 40 | 158 | 283 | 0 | 868 |
| [before_replicas3.json](../out/before_replicas3.json), 3 schedulers | 1582 | 35 | 40 | 144 | 40 | 35 | 0 | 0 | 683 |
| [before_hang05.json](../out/before_hang05.json), hang rate 0.05 | 567 | 168 | 36 | 14 | 40 | 159 | 0 | 0 | 530 |
| [before_conc120.json](../out/before_conc120.json), concurrency/workers 120 | 5287 | 9090 | 516 | 196 | 112 | 2305 | 182 | 24 | 1633 |
| [before_replicas1.json](../out/before_replicas1.json), one scheduler (isolation run) | 1594 | 123 | 63 | 144 | 40 | 113 | 0 | 14 | 728 |

`dials after PTP` is the report's `dials_after_ptp` metric: the number of CDRs
occurring after a borrower already had a PTP CDR. It is not the number of PTP
calls or PTP borrowers.

The two default reports differ materially despite the same default seed; the
simulator is real-time and timing-sensitive. Keep both reports visible rather
than treating one as a deterministic expected value. In particular, use
scenario comparisons and repeated runs, not a single noisy run, for causal
claims.

## Symptom-to-cause map

| Symptom / claim | Root cause | Evidence |
|---|---|---|
| Three borrowers called twice within minutes | A borrower remains pending after `fetch_due()` and can be selected/enqueued again on later ticks while prior queue entries are outstanding. Multiple scheduler replicas can race on the same pending rows as a second duplication path. Dispatcher status check is not an atomic ownership claim. | [pacer/store.py](../pacer/store.py:77) selects pending due rows without claiming them. [pacer/scheduler.py](../pacer/scheduler.py:38) enqueues every returned borrower each tick, and [pacer/config.py](../pacer/config.py:19) configures batches of 200 while [pacer/config.py](../pacer/config.py:20) sets a 300-item high-watermark. Saved default queue depth reaches 697; even the one-scheduler run reaches 498 and records 63 duplicates (<10m). Thus repeat enqueueing is sufficient to cause duplicates; multi-replica races can add to them. |
| A borrower is called again immediately after promise to pay | The dispatcher does not re-read or revalidate PTP state at dial time. PTP is represented only as a call outcome; no PTP guard prevents a second queued item from dialing. | [pacer/dispatcher.py](../pacer/dispatcher.py:22) fetches the borrower but only rejects `status == "in_progress"`; [pacer/store.py](../pacer/store.py:115) schedules retry without PTP-specific quarantine. Saved default: 223 PTP-follow-up dials; independent default rerun: 282. |
| Calls at 19:20 and 19:41 | Enqueue-time window checking is insufficient, and the hour comparison is inclusive at 19:00. A queued item can dial after the window is closed. The conc120 run demonstrates this once throughput is sustained. | [pacer/scheduler.py](../pacer/scheduler.py:34) checks only when a scheduler tick runs. [pacer/compliance.py](../pacer/compliance.py:7) uses `now.hour <= window_end.hour`, which accepts every minute of 19:00. [pacer/dispatcher.py](../pacer/dispatcher.py) has no dial-time check. Conc120 baseline: 24 out-of-window dials, latest 19:58:47. |
| Dials/hour fall off a cliff; queue full and 40 rows stuck | Hung/unhandled work does not release the slot or reset borrower state. Workers can also leave `handle()` on `TimeoutError`; cleanup is not in `finally`. `in_progress` rows therefore remain stuck and the 40-slot pool is exhausted. | [pacer/dispatcher.py](../pacer/dispatcher.py:31) acquires a slot, [pacer/dispatcher.py](../pacer/dispatcher.py:45) and [pacer/dispatcher.py](../pacer/dispatcher.py:51) only release on selected paths, while [pacer/dispatcher.py](../pacer/dispatcher.py:79) logs an unhandled exception without cleanup. [pacer/telephony.py](../pacer/telephony.py:76) can wait 3600 simulated seconds; the dispatcher timeout is 600 seconds in [pacer/config.py](../pacer/config.py:23). Saved default: 40 stuck rows and dials/hour fall from 795 at 08:00 to 7 at 18:00; the independent rerun falls from 637 to 0. Conc120 has 112 stuck rows. |
| Restart recovers for roughly two hours, then dies again | A restart resets the process-local slot pool, which can restore local capacity, but it does not repair the missing cleanup/lease-recovery path. Do not infer that production `in_progress` database rows were cleared: RDS state should survive a task restart, and the incident provides no post-restart DB snapshot. | [pacer/main.py](../pacer/main.py:26) creates a process-local `SlotPool`; [pacer/slots.py](../pacer/slots.py:8) stores its `in_use` count in memory. The same worker cleanup defect can exhaust slots again. Production restart recovery mechanism remains unverified without task/queue/DB telemetry. |
| Borrowers show 3/3 attempts despite 0–1 rings | Attempt count and attempt-row insertion occur before the vendor call and before vendor acceptance. 429 responses and our own failures therefore burn DB attempts even though no CDR was created. | [pacer/dispatcher.py](../pacer/dispatcher.py:33) increments attempts, [pacer/dispatcher.py](../pacer/dispatcher.py:35) creates the attempt row, and only later calls the vendor at [pacer/dispatcher.py](../pacer/dispatcher.py:41). Vendor 429 semantics are defined at [pacer/telephony.py](../pacer/telephony.py:9). Saved default: 184 attempts burned without a CDR; independent default rerun: 44. |
| GLM p95 rose around 10:30; is it causing the throughput drop? | GLM is not a direct call in the pacer dispatch path, but the timing in the thread matters: CPU scale-out from 2 to 6 tasks was reported at about 10:15, before the GLM p95 increase. That sequence makes scaling/resource contention a possible common factor; it does not establish that GLM latency caused dial collapse. Distinguish correlation from direct dependency and compare per-task CPU, slot use, call starts, and GLM timing. | [pacer/dispatcher.py](../pacer/dispatcher.py) invokes `MockTelephony.dial()` and does not invoke an LLM. Incident timeline: ECS scale-out ~10:15; Langfuse p95 increase ~10:30. Baseline run shows falling dials and stuck slots, but cannot resolve a 15-minute production correlation. |
| "Raise max_concurrency to 120" | More concurrency can raise throughput while channels bind, but scaling linearly past the vendor ceiling is wrong and unsafe without a shared limiter. `telephony.py` generates 2s carrier errors, 5s busy calls, 30–45s no-answers, and 120–360s connected calls; 2% can hang, while the configured dispatcher timeout caps a wait at 600s. Applying those probabilities and the timeout cap gives an approximate mean slot occupancy of 123s and a healthy 40-channel theoretical ceiling near 1,170 starts/hour, below the vendor ceiling of 1,800/hour. At 120 channels, the channel ceiling exceeds 1,800/hour, so the vendor cap binds. Observed hour 8 rises from 795 (40 channels) to 1,633 (120), but the 120 run also gets 9,090 429s across the day and 24 out-of-window calls. | [pacer/config.py](../pacer/config.py:13) sets 40 default channels, [pacer/config.py](../pacer/config.py:23) sets a 600s dial timeout, and [pacer/main.py](../pacer/main.py:21) reads a per-process concurrency setting. [pacer/telephony.py](../pacer/telephony.py:47) sets 30 starts per rolling 60s; durations/outcomes are at [pacer/telephony.py](../pacer/telephony.py:76). The idealized mean is `0.02*600 + 0.98*(0.05*2 + 0.10*5 + 0.45*37.5 + 0.40*240) = 123.2s`; this is about `40*3600/123.2 = 1,169` starts/hour before overhead. The 120-channel equivalent is about 3,507/hour, above the vendor's 1,800/hour. The estimate is an idealized bound; observed 40-channel throughput is lower due to leaks, setup/DB overhead, and scheduling. |
| PII appeared in the lender audit export | The incident-format log emitted name, phone, and amount. The current dispatcher has since been narrowed to borrower ID, but there is still no redaction safety net for future or exception-derived log messages. | The current dial record is only `borrower=%s` at [pacer/dispatcher.py](../pacer/dispatcher.py:69); [pacer/logging_utils.py](../pacer/logging_utils.py:5)–14 has no filter. The historical default reports had thousands of phone-bearing lines; the latest saved T6 seed-1 report has `log_lines_with_phone_numbers = 0`, and the current `logs/pacer.log` scan also finds zero phone- or INR-bearing lines. |
| ECS 2→6→2 tasks and "health checks were green all day" | CPU is the autoscaling signal, but it does not measure vendor starts or usable slots. The container health command always exits successfully; green is not evidence of worker or dialing health. Scaling can also change total local channel capacity and scale-in can interrupt work. | [infra/main.tf](../infra/main.tf:162) scales from CPU; [infra/main.tf](../infra/main.tf:116) sets a 30-second stop timeout and [infra/main.tf](../infra/main.tf:125) configures `exit 0` as health check. [pacer/main.py](../pacer/main.py:20) has no signal handler or drain state. |
| 30+ calls cut off around 18:00 | ECS stop/shutdown behavior has no lease-aware handoff. Current Fargate `stopTimeout` is 30 seconds, and even the Fargate maximum of 120 seconds cannot wait for the configured 600-second dial timeout. Drain must stop claiming, finish what fits, release unstarted leases, and let expired/released work be reclaimed; it cannot rely on waiting ten minutes in one task. | [infra/main.tf](../infra/main.tf:116) sets 30 seconds. [pacer/config.py](../pacer/config.py:23) allows a 600-second dial timeout; [pacer/main.py](../pacer/main.py:20) begins service execution without a SIGTERM handler. [pacer/telephony.py](../pacer/telephony.py:92) has connected calls lasting 120–360s and line 76's 3600s hang. |
| RDS reachable from public internet | Database SG opens PostgreSQL to `0.0.0.0/0`, and RDS is explicitly public. | [infra/main.tf](../infra/main.tf:38) opens 5432 to all IPv4; [infra/main.tf](../infra/main.tf:58) sets `publicly_accessible = true`. |
| Which AWS region / data residency | The deployed provider and task resources are pinned to `us-east-1` in the reviewed configuration. This is not evidence that the lender's India-only requirement is met. | [infra/main.tf](../infra/main.tf:15), [infra/main.tf](../infra/main.tf:114), and [infra/main.tf](../infra/main.tf:133) use `us-east-1`; no India-specific region or backup policy is present. |
| CloudWatch log cost growing | The log group has no retention, so CloudWatch keeps an unbounded line history. PII-heavy per-call logs multiply the bill. | [infra/main.tf](../infra/main.tf:68) defines the log group with no `retention_in_days`; [pacer/dispatcher.py](../pacer/dispatcher.py:37) emits multiple PII-bearing lines per call. |

## Wrong or misleading INCIDENT.md claims

1. **“The queue is full and nothing is stuck in the DB.”** The baseline queue is
   large, but 40 borrowers are also stuck in `in_progress`; these states are
   not mutually exclusive.
2. **The question “Is the LLM slowing calls?”** The pacer dispatch path does not
   call an LLM, and ECS scale-out at about 10:15 preceded the reported GLM p95
   increase at about 10:30. This weakens a direct-LLM-cause claim but does not
   rule out a shared resource/timing relationship; the production telemetry
   needed to prove that relationship is not included.
3. **“More channels means more throughput” as an unqualified fix.** More
   channels do raise observed hour-8 dials from 795 to 1,633, so the direction
   is valid while channel capacity binds. It is not a safe linear scaling
   strategy: 120 concurrency produces 9,090 429s and 24 out-of-window calls
   without a global vendor limiter and dial-time compliance check.
4. **“Health checks were green all day” as evidence of service health.** This
   is an observed status, not proof: the ECS probe always executes `exit 0`.

The reported restart recovery and 18:00 call cutoffs are observations, not
incorrect claims; their causes remain hypotheses pending production telemetry.

## Unreported findings

- **Worker exceptions are swallowed at the worker level** but borrower state and
  slots are not released.
- **The service entrypoint does not wire to the infrastructure's RDS or SQS.**
  In this repository it constructs the in-memory stand-ins despite the
  infrastructure defining external resources; [pacer/main.py](../pacer/main.py:24)
  creates `Store(clock)` and [pacer/main.py](../pacer/main.py:25) creates an
  `asyncio.Queue`. This is a deployment integration gap in the assessed code,
  not evidence about the running production artifact.
- **SQS visibility is shorter than call handling.** Production queue visibility
  is 60 seconds versus a configured 600-second dial timeout, making
  redelivery/duplicate work possible. Evidence: [infra/main.tf](../infra/main.tf:25)
  sets `visibility_timeout_seconds = 60`; [pacer/config.py](../pacer/config.py:23)
  sets `dial_timeout_s = 600`. The simulator uses an in-memory queue, so this
  specific redelivery path is not reproduced there.
- **Scheduler replicas have no atomic claim or deduplication key** beyond the
  shared status read, so N-replicas remains unsafe.
- **Call counting differs between Pacer DB and vendor CDRs**: Pacer attempts
  are incremented before the vendor accepts the call.
- **The over-attempt-cap report is CDR-based, not a count of Pacer DB attempts.**
  [sim/report.py](../sim/report.py:35) counts borrowers with more than three
  vendor CDRs; a vendor 429 is not a CDR, as specified by
  [pacer/telephony.py](../pacer/telephony.py:9). The saved default report's 193
  over-cap borrowers versus 0 in the 3-scheduler report cannot be explained by
  429s. Duplicate enqueue/dispatch timing is a plausible contributor, but a
  single real-time run does not establish why the counts differ: the
  one-scheduler isolation run also has 0 over-cap borrowers despite 63
  duplicate-within-10m CDRs. Repeat identical settings and inspect per-borrower
  enqueue/CDR traces before attributing the difference.
- **The compliance check has an off-by-one-hour bug**: it accepts 19:xx rather
  than only start times up to 19:00:00.
- **Each ECS task reads its own `MAX_CONCURRENCY`** and CPU-based scaling can
  change the effective number of channels without a global trunk budget.
- **RDS encryption and backups are disabled**: [infra/main.tf](../infra/main.tf:60)
  has `storage_encrypted = false`, [infra/main.tf](../infra/main.tf:61) has
  `backup_retention_period = 0`, and [infra/main.tf](../infra/main.tf:59) has
  `multi_az = false`. No explicit RDS subnet group is attached; the `private_subnet_ids`
  variable is declared at [infra/main.tf](../infra/main.tf:20) but not used by
  the DB resource.
- **Credentials are embedded as plaintext configuration** (the values are not
  reproduced here): the DB password attribute is in
  [infra/main.tf](../infra/main.tf:57), and DB/vendor values are put directly
  into task environment variables at [infra/main.tf](../infra/main.tf:120) and
  [infra/main.tf](../infra/main.tf:121).
  The task policy grants `Action = "*"` and `Resource = "*"` at
  [infra/main.tf](../infra/main.tf:92) and [infra/main.tf](../infra/main.tf:93).
- **No log encryption or retention is defined**, and no log exclusion/PII filter
  exists.
- **No deployment circuit breaker, autoscaling alarm, minimum healthy percent,
  or SQS backlog scaling is present**.
- **Fargate shutdown cannot wait through a maximum-length call.** The task
  currently has a 30-second stop   timeout at [infra/main.tf](../infra/main.tf:116);
  Fargate's 120-second maximum is still below the 600-second application dial
  timeout at [pacer/config.py](../pacer/config.py:23). Correct shutdown must
  stop claiming and release/relinquish unstarted leases for later reclamation,
  rather than depending on a 10-minute in-task drain.

## Existing test coverage gap

The existing tests pass because they cover only retry timing, a small compliance
predicate, and in-process slot acquisition/release:

- [test_retry.py](../tests/test_retry.py) checks backoff arithmetic.
- [test_compliance.py](../tests/test_compliance.py) checks broad hour values and
  attempt caps, but not exact dial-time boundaries or 19:xx.
- [test_slots.py](../tests/test_slots.py) checks acquire/release under one
  process.

There was no hanging-call dispatcher test; T1 adds that coverage. Remaining
gaps are scheduler multi-replica tests, vendor 429/CDR reconciliation tests,
PTP revalidation, SIGTERM/drain, and health/log/infra tests. Passing tests
therefore do not yet demonstrate that the campaign is safe.

## T1 fix evidence

The hung-call root cause was [pacer/dispatcher.py](../pacer/dispatcher.py:31),
where the slot was acquired and borrower marked `in_progress` before the
vendor call, but only success and selected error branches released them.
An `asyncio.TimeoutError` escaped `handle()` and left both records in use.

The original code failed a new [tests/test_dispatcher.py](../tests/test_dispatcher.py)
hung-call test with `TimeoutError`; the slot remained in use and the borrower
status remained `in_progress`. After the fix, the test passes and asserts
`slots.free == 1` and `status == "pending"`.

The fix in [pacer/dispatcher.py](../pacer/dispatcher.py) applies
`asyncio.wait_for` and a `finally` cleanup that resets only a borrower still
owned as `in_progress`, then releases the local slot. The store-side cleanup
is in [pacer/store.py](../pacer/store.py). T1 verification removed
`stuck_in_progress` in all four required reports (seed 1, seed 2, 3 schedulers,
and 5% hangs).

## T2 fix evidence

The original scheduler called `fetch_due()` and enqueued all returned rows
without changing borrower ownership. Two scheduler replicas could therefore
return the same row, and later ticks could return it again while it remained
pending. The original two-scheduler regression test failed with
`sum(counts) == 2` and `queue.qsize() == 2`.

[pacer/store.py](../pacer/store.py) now has `claim_due()` and a conditional
atomic update that sets `claim_owner` and `claim_until`. It reclaims expired
leases only after `claim_until`. [pacer/scheduler.py](../pacer/scheduler.py)
enqueues only the rows returned by `claim_due()` and carries the owner in
`QueueItem`. [pacer/dispatcher.py](../pacer/dispatcher.py) rejects a queue
item unless `claim_is_current()` confirms owner and lease. The 429 branch no
longer bypasses the scheduler by re-enqueueing an ownerless item.

After T2, the two-scheduler and wrong-owner tests pass. The campaign's
duplicate metric dropped from T1 values of 4013/2861/1858/2628 to
20/15/5/70 in the four required T2 scenario runs. Remaining duplicates need
the T3 PTP/dial-time revalidation and are not evidence that T2's atomic claim
failed.

### T2 duplicate follow-up

The remaining duplicate pairs have two claim/retry causes:

1. The claim lease was exactly 600 seconds, equal to the dial timeout. A
   call could cross the reclaim boundary or wait in queue after claiming.
   The dispatcher now renews the owner lease to `dial_timeout_s + 60` before
   dialing.
2. HTTP 429 work used `schedule_retry(..., now, ...)`, making it immediately
   eligible again. It now uses `next_attempt_at()` with the normal 30-minute
   linear backoff.

The store also records `last_dial_started_at` at vendor invocation and blocks
a claim for 600 seconds. 429s clear that timestamp because no CDR was placed.
This is a DB guard shared by all pods, not an in-process cooldown.

CDR/attempt evidence: trace pairs showed a hung CDR followed by a later CDR
and attempt rows with attempt_no 1 then 2. A separate attempt snapshot showed
a 429 attempt row with no CDR followed later by a real attempt. This confirms
429 and lease timing must be separated from vendor CDRs.

## T3: dial-time borrower revalidation

Root cause: `pacer/dispatcher.py` fetches the borrower before acquiring a slot
and renewing the lease, but it does not revalidate the current stored state
immediately before vendor invocation. A promise-to-pay can be recorded while
an already-claimed queue item waits, yet the dispatcher can still call
`tel.dial()`. The queued item's initial borrower snapshot can also become stale
for `status`, `attempts`, and `last_dial_started_at`.

Evidence: the baseline report has `dials_after_ptp` = 16. The remaining
duplicates in the T2 campaign runs include PTP outcomes; in the simulator,
`pacer/store.py` persists PTP as `last_outcome = "ptp"` and
`pacer/telephony.py` (unchanged) also creates a CDR for the first placement.
The dispatcher in `pacer/dispatcher.py` does not currently check
`last_outcome`, `attempts`, `status`, or `last_dial_started_at` at the
vendor-call boundary.

Required fix: refresh and validate borrower state under the store transaction
immediately before dialing. Reject if PTP is recorded, the borrower is done or
over the attempt cap, the dial cooldown is still active, or the queue owner no
longer holds a live claim.

## T4: dial-time calling window

Root cause: `pacer/scheduler.py` checks the calling window only while enqueuing
work, and `pacer/dispatcher.py` does not check the window immediately before
vendor invocation. Queued work can therefore wait until after 19:00. In
addition, `pacer/compliance.py` compares only the hour and uses an inclusive
end-hour check, so it accepts every minute from 19:00:00 through 19:59:59.

Evidence: [pacer/scheduler.py](../pacer/scheduler.py:34) performs the window
check in `tick()`, while [pacer/dispatcher.py](../pacer/dispatcher.py) invokes
`tel.dial()` with no compliance check. [pacer/compliance.py](../pacer/compliance.py:7)
implements `now.hour <= window_end.hour`. The untouched baseline reports
1007 out-of-window dials and latest_dial 20:02:36 in `out/before.json`;
the concurrency-120 baseline has 24 out-of-window dials and a latest dial at
19:58:47. The 19:xx hour bug is therefore independently present at the
predicate level and at the missing dial-time boundary.

Required fix: use a timezone-aware instant and exact start/end times
(`08:00:00 <= now < 19:00:00`) at the dispatcher boundary, not only at
scheduler enqueue. Items that miss the window must be released/dropped rather
than dialed; if they remain retryable for another calling day, this
implementation must schedule or requeue them explicitly rather than silently
retrying after 19:00.

T4 fix evidence: `pacer/compliance.py` now normalizes timestamps to
Asia/Kolkata and compares exact start/end times. `pacer/dispatcher.py` checks
the estimated vendor start immediately before dispatch and reschedules work to
08:00 the next day if it would cross 19:00. `pacer/store.py` releases the claim
and clears no-attempt work without incrementing `attempts`.

Verification: seed 1, seed 2, 3 replicas, 5%-hang, and concurrency-120 all
report `out_of_window_dials = 0`. Latest CDR timestamps are before 19:00 in
the five final `out/after_t4_*.json` reports.

## T5: attempt accounting

Root cause: `pacer/dispatcher.py` increments `borrowers.attempts` and inserts
a `call_attempts` row before vendor invocation. A 429 and an own dispatch
exception therefore leave attempt state that is not supported by a vendor CDR.

Evidence: post-T4 baselines had `attempts_burned_without_dial` of 822 for seed
1, 703 for seed 2, 1812 for 3 replicas, and 396 for 5%-hang in
`out/before_t5_*.json`. The original code's 429 test increased
`borrowers.attempts` from 0 to 1 and left an attempt row.

T5 fix evidence: the dispatcher records an attempt only after a successful
vendor return, after a vendor/carrier `TelephonyError`, or after a timeout for
which the vendor CDR establishes a placed call. 429 and generic dispatcher
exceptions do not increment or insert.

## T6: global vendor start-rate limit

Root cause: dispatcher workers invoke the vendor directly with no shared
rate-limit admission step. The vendor allows at most 30 starts in a rolling
60-second window, but independent pods/workers can submit starts concurrently.
The existing 429 handler does back off using the normal retry policy, but that
only reacts after the vendor has already rejected a request; it does not
coordinate starts across pods.

Evidence: [pacer/dispatcher.py](../pacer/dispatcher.py:98) invokes
`self.tel.dial()` without a limiter. The vendor's rolling-window limit is
30 starts per 60 seconds at [pacer/telephony.py](../pacer/telephony.py:47),
and [pacer/telephony.py](../pacer/telephony.py:59) raises 429 when the limit
is reached. A current post-T5 run with `--concurrency 120` placed 16,560 calls
and recorded 31,547 vendor 429s in
[out/before_t6_concurrency120.json](../out/before_t6_concurrency120.json).
A current three-scheduler run at default concurrency placed 10,644 calls and
recorded 1,522 429s in
[out/before_t6_replicas3.json](../out/before_t6_replicas3.json). Both reports
were captured before T6 changes.

T6 adds an atomic reservation in `Store.reserve_vendor_start()` at
[pacer/store.py:73](../pacer/store.py:73), using the shared
`vendor_start_limiter` row and a 2.2-second minimum spacing. Dispatcher
admission and wait/recheck logic is at
[pacer/dispatcher.py:122](../pacer/dispatcher.py:122); 429 continues to use
the normal retry backoff. The regression test at
[tests/test_dispatcher.py:150](../tests/test_dispatcher.py:150) failed on the
original code with vendor 429s and passes with the limiter.

Authorized verification was limited to seed 1 and concurrency 120. The final
concurrency-120 report changed from 16,560 placed dials / 31,547 vendor 429s
to 14,498 placed dials / 1 429 in
[out/after_t6_concurrency120.json](../out/after_t6_concurrency120.json).
Seed-1 default recorded 5,969 placed dials / 0 429s in
[out/after_t6_seed1.json](../out/after_t6_seed1.json); two repeats recorded
4,698 and 4,906 dials, also with 0 429s. The default run is materially below
the post-T5 report (11,446 dials / 1,102 429s). The concurrency-120 run
recorded 980–1,499 dials/hour versus about 1,000–1,700 before T6, with 1
remaining 429. Treat default-throughput reduction and run-to-run variation as
unresolved observations; do not infer that the limiter alone caused them
without additional instrumentation. A first post-change run had one CDR at
19:00:02.2, exposing that the prior 1-second T4 allowance was insufficient
under simulated scheduling jitter. The guard was increased to five seconds,
and a regression test fails with the 1-second guard and passes with five.

## T7: PII redaction in logs

Root cause: the incident-format dispatcher log included borrower name, phone,
and amount. The current dial log has already been reduced to borrower ID, but
the configured logging handler has no redaction filter, so later log
statements or exception text can reintroduce 10-digit phone numbers or INR
amounts.

Evidence: [pacer/dispatcher.py](../pacer/dispatcher.py:69) currently logs
only the borrower ID; [pacer/logging_utils.py](../pacer/logging_utils.py:5)
through 14 installs a plain formatter without a filter. The historical
reports recorded thousands of lines with phone numbers. The saved T6 seed-1
report now records `log_lines_with_phone_numbers = 0`, and a scan of the
current `logs/pacer.log` finds zero matching phone and INR patterns. This
shows the direct fields were removed, but does not protect against regressions
or sensitive values in exception messages.

T7 adds a handler filter and exception formatter that redact 10-digit numbers
and INR amounts; dispatcher errors no longer interpolate vendor exception
text or emit tracebacks. A focused test failed before this change by finding
the raw phone in the configured log, and now verifies both ordinary messages
and formatted exceptions are scrubbed. The dial-log regression confirms that
the borrower name and phone are absent from dispatch records.

## T8: shutdown drain and health

Original root cause: [pacer/main.py](../pacer/main.py:20) started worker and scheduler
tasks and waits on `asyncio.gather()` at line 33, but installs no SIGTERM or
SIGINT handlers, has no drain deadline, and never releases queued leases on
exit. [pacer/dispatcher.py](../pacer/dispatcher.py:184) stops workers from
starting another loop iteration only if its stop event is set; `main.py`
never sets it. There is no application health endpoint or worker/dial
liveness check. ECS therefore reports healthy unconditionally through
`exit 0` at [infra/main.tf](../infra/main.tf:261)–262.

Evidence: a signal currently terminates the process without coordinating the
40 workers, scheduler, in-flight calls, or queued borrower leases. The task
definition gives Fargate only 30 seconds to stop at
[infra/main.tf](../infra/main.tf:229), while the configured vendor timeout is
600 seconds at [pacer/config.py](../pacer/config.py:23); Fargate's 120-second
maximum still cannot guarantee a 600-second call completes. The implementation
needs a stop event, bounded drain, lease release for not-yet-started queue
items, and an ECS health probe backed by worker liveness and a recent
heartbeat/dial. Even with a 660-second application drain, the current ECS
stop-time limit remains a deployment constraint and must be documented rather
than represented as a guarantee.

T8 installs SIGTERM/SIGINT handlers, sets a shared stop event, interrupts the
scheduler wait, prevents workers from dialing after drain begins, waits up to
`SHUTDOWN_TIMEOUT_S` (default 660 seconds) for active worker tasks, and
releases queued borrower leases using their owner IDs before exit. A simulated
SIGTERM during a delayed dial passes with the call completed and the
still-queued borrower returned to `pending` with its lease cleared.
`GET /health` now returns healthy only when worker tasks are alive and a
10-second heartbeat or successful dial is no older than 30 seconds; ECS
probes this endpoint instead of unconditional `exit 0`.

The ECS definition now requests the Fargate maximum 120-second stop timeout,
but that is still shorter than the 600-second dial timeout and the app's
660-second drain. This code cannot guarantee completion of long calls under
the platform's forced-stop limit; production rollout must include an ECS
draining/task-protection or lease-handoff design, and the 120-second limit
must not be described as a full 660-second drain.

## Follow-up: validate dial eligibility after the vendor-slot wait

The saved reports show the first nonzero seed-1 duplicate/PTP metrics were
already present after T5 (35 / 5), despite the T4 seed-1 report being 0 / 0.
Among T6–T8, T6 introduced the missing final-validation gap: commit `3898b86`
removed the `pre_dial_allowed()` and lease-renewal checks from `Dispatcher`
when it added vendor-slot waiting. `reserve_vendor_start()` validates when it
reserves a slot, but no longer rechecked lease ownership, PTP, or cooldown
after the wait and immediately before `tel.dial()`. The saved T6 seed-1 report
rose to 152 duplicates / 31 post-PTP dials. T7 only changes logging; T8 adds
shutdown/health behavior and scheduler timing, so its later 211 / 57 report
does not identify T8 as the source of the missing guard.

The dispatcher now calls the existing store-backed `pre_dial_allowed()` after
the slot wait and immediately before vendor invocation, checking owner/lease,
terminal PTP state, attempt cap, and cooldown. Regression tests force each
state to change after slot reservation; all three failed before the guard and
pass with it. A final dial-time window check also handles the added DB read
crossing the 19:00 boundary. The single follow-up seed-1 run reports 80
duplicates / 16 post-PTP dials and zero out-of-window dials. These aggregates
remain nonzero, so the change is not represented as a complete campaign-level
resolution.

Overlap-call RCA (2026-11-28): `Store.reserve_vendor_start()` previously timestamped calls only after vendor completion, allowing concurrent workers past cooldown; [pacer/store.py:73](../pacer/store.py:73) now reserves timestamp/in-flight attempt atomically, and [pacer/store.py:386](../pacer/store.py:386) finalizes attempt, PTP, and lease in one transaction.
Evidence: [tests/test_dispatcher.py:147](../tests/test_dispatcher.py:147) failed first with two calls; after the fix 38 tests pass and seed 1 / 3 replicas both show 0 duplicates and 0 post-PTP dials, with 1 late call in seed 1 and 1 attempt without CDR in replicas 3.

Late-dial RCA (2026-11-28): [pacer/dispatcher.py:77](../pacer/dispatcher.py:77) rechecked the current time after pacing, not the reserved start time; untouched seed-7 report shows 2 out-of-window dials, latest 19:00:10.832.
End-of-day RCA: [pacer/scheduler.py:33](../pacer/scheduler.py:33) claims through 19:00 and [pacer/dispatcher.py:47](../pacer/dispatcher.py:47) marks work in progress before slot waiting; queued claims remain stranded at shutdown (382 in_progress in the same baseline).