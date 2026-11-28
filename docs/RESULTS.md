# Baseline Results

Untouched-code scenario reports. Metrics are from vendor CDRs unless they
explicitly refer to DB state/attempts or log scanning. `Dials after PTP` is
`dials_after_ptp` (subsequent CDRs after a PTP CDR), not PTP call count.

| Report / scenario | Dials | 429s | Dups <10m | Dials after PTP | Stuck | Attempts burned w/o CDR | Borrowers >3 CDRs | Out of window | Hour-8 dials |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| [before_default.json](../out/before_default.json), default (seed 7, 2 schedulers) | 2160 | 370 | 142 | 223 | 40 | 184 | 193 | 0 | 795 |
| [before.json](../out/before.json), independent default rerun | 2152 | 52 | 106 | 282 | 40 | 44 | 252 | 0 | 637 |
| [before_seed2.json](../out/before_seed2.json), seed 2 | 2041 | 255 | 190 | 246 | 40 | 158 | 283 | 0 | 868 |
| [before_replicas3.json](../out/before_replicas3.json), 3 schedulers | 1582 | 35 | 40 | 144 | 40 | 35 | 0 | 0 | 683 |
| [before_hang05.json](../out/before_hang05.json), hang rate 0.05 | 567 | 168 | 36 | 14 | 40 | 159 | 0 | 0 | 530 |
| [before_conc120.json](../out/before_conc120.json), concurrency/workers 120 | 5287 | 9090 | 516 | 196 | 112 | 2305 | 182 | 24 | 1633 |
| [before_replicas1.json](../out/before_replicas1.json), one scheduler | 1594 | 123 | 63 | 144 | 40 | 113 | 0 | 14 | 728 |

The one-scheduler run still has 63 duplicate CDRs within 10 minutes, so
duplicate scheduling is not solely a multi-replica race. The scheduler fetches
pending borrowers without claiming them; later ticks can enqueue them again
while earlier queue entries wait. Multiple replicas add another race path.

`borrowers_over_attempt_cap` counts borrowers with more than three vendor CDRs,
not borrowers whose DB attempt counter exceeds three. 429s do not create CDRs.
The 193 default vs 0 in the 3-scheduler report is not explained by the 429
count; timing-dependent duplicate enqueue/dispatch is plausible but requires
repeated same-condition runs and per-borrower tracing to establish.

## Capacity interpretation

The telephony mock has 30 starts per rolling 60 seconds (1,800/hour). With
40 channels, the channel pool is the lower theoretical bound: weighted call
occupancy is about 123 seconds using the configured 600-second timeout for
the 2% hang case:
`0.02*600 + 0.98*(0.05*2 + 0.10*5 + 0.45*37.5 + 0.40*240) = 123.2s`.
That gives approximately 1,169 starts/hour for 40 continuously busy, healthy
channels. The first-hour default report records 795; the difference is
consistent with implementation losses and overhead, including leaked slots.
At 120 channels, the channel-only bound exceeds 1,800/hour, so the vendor cap
becomes binding. The conc120 run reached 1,633 dials in hour 8 but generated
9,090 429s across the day. Thus increasing concurrency can produce close to
2x observed first-hour throughput, but it is not safe without global rate
limiting and dial-time compliance enforcement.

The two default reports materially differ despite the same seed because the
simulator is real-time and timing-sensitive. Keep both; do not treat one run as
a deterministic expected value.

## T1 before/after

| Scenario | Before dials | T1 dials | Before stuck | T1 stuck |
|---|---:|---:|---:|---:|
| Seed 1 / default | 1580 | 11837 | 40 | 0 |
| Seed 2 / default | 2041 | 12057 | 40 | 0 |
| 3 schedulers | 1582 | 12420 | 40 | 0 |
| Hang rate 0.05 | 567 | 10675 | 40 | 0 |

T1 removes `stuck_in_progress` in all required runs and keeps throughput
non-zero through the hang scenario. The 5% hang scenario had 10,675 dials.
Later tasks address duplicate, PTP, window, and attempt metrics revealed once
slot leakage stops.

## T2 before/after

| Scenario | T1 dials | T2 dials | T1 dup <10m | T2 dup <10m | T2 stuck |
|---|---:|---:|---:|---:|---:|
| Seed 1 / default | 11837 | 6109 | 4013 | 20 | 547 |
| Seed 2 / default | 12057 | 5914 | 2861 | 15 | 560 |
| 3 schedulers | 12420 | 4888 | 1858 | 5 | 656 |
| Hang rate 0.05 | 11009 | 5947 | 2628 | 70 | 305 |

The 429 requeue bypass was removed, and T2's scheduler claim prevents repeated
same-borrower enqueueing. The large reduction in duplicate CDRs is the primary
T2 effect. The final `in_progress` counts are queue/lease state at simulation
end and are not evidence of a worker slot leak. The campaign CLI does not run
the `main.py` signal shutdown path; T8's drain behavior is verified separately
with a simulated SIGTERM test.

## T2 follow-up results

After lease renewal, 429 backoff, and a shared 600-second dial-start guard:

| Scenario | Dials | 429s | Dups <10m | Stuck |
|---|---:|---:|---:|---:|
| Seed 1 | 8558 | 672 | 44 | 319 |
| Seed 2 | 8298 | 639 | 58 | 536 |
| 3 schedulers | 7416 | 881 | 35 | 719 |
| Hang rate 0.05 | 7946 | 555 | 74 | 296 |

These values vary by seed and wall-clock timing; they are evidence, not
deterministic targets. The guard has focused coverage for 599 seconds versus
600 seconds, wrong-owner claims, expired claims, and 429 backoff/clearing.

## T3 before/after

| Scenario | T2 / before PTP metric | T3 dials after PTP | T3 duplicates <10m | T3 429s |
|---|---:|---:|---:|---:|
| Seed 1 / default | 16 (independent `out/before.json`) | 0 | 0 | 339 |
| Seed 2 / default | Not separately baselined for T3 | 0 | 0 | 365 |
| 3 schedulers | Not separately baselined for T3 | 0 | 0 | 433 |
| Hang rate 0.05 | Not separately baselined for T3 | 0 | 0 | 369 |

The T3 implementation revalidates live DB state immediately after claim renewal
and before vendor invocation. PTP, done/capped status, wrong/expired ownership,
and the 10-minute dial cooldown all block dialing in the store. PTP closes the
borrower independently of the cooldown. The campaign's required PTP metric is
zero in seed 1, seed 2, three-replica, and 5%-hang runs.

## T4 before/after

| Scenario | Before out of window | T4 out of window | Before latest dial | T4 latest dial |
|---|---:|---:|---|---|
| Seed 1 | 460 | 0 | 19:59:27 | 18:59:56 |
| Seed 2 | 589 | 0 | 20:00:54 | 18:59:59 |
| 3 schedulers | 505 | 0 | 20:02:19 | 18:56:46 |
| Hang rate 0.05 | 530 | 0 | 20:03:16 | 18:59:56 |
| Concurrency 120 | 24 | 0 | 19:58:47 | 15:12:21 |

Before values are the saved T3 scenario reports and the untouched
`before_conc120.json` baseline. T4 final values are in
`out/after_t4_seed1.json`, `out/after_t4_seed2.json`,
`out/after_t4_replicas3.json`, `out/after_t4_hang05.json`, and
`out/after_t4_concurrency120.json`.

T4 uses exact IST `[08:00, 19:00)` boundaries and reschedules out-of-window
work to 08:00 on the next day without incrementing borrower attempts or
placing a vendor CDR. The 5-second dispatch allowance prevents the vendor API
delay from turning a near-19:00 dispatch into an out-of-window CDR.

## T5 before/after

| Scenario | Before burned attempts | T5 burned attempts | Before `>3` CDR borrowers | T5 `>3` CDR borrowers |
|---|---:|---:|---:|---:|
| Seed 1 | 822 | 0 | 0 | 0 |
| Seed 2 | 703 | 0 | 0 | 0 |
| 3 schedulers | 1812 | 0 | 0 | 0 |
| Hang rate 0.05 | 396 | 0 | 0 | 0 |

Before values are the post-T4 reports in `out/before_t5_*.json`; T5 final
values are in `out/after_t5_*.json`. In all four required scenarios,
`attempts_burned_without_dial` is zero and `borrowers_over_attempt_cap` is
zero. The focused pytest test confirms that 429 and dispatcher-owned errors
leave DB attempts and attempt rows at zero, while successful and hung calls
keep DB attempt counts equal to per-borrower CDR counts.

## T6 global rate limiter

Only the authorized seed-1 default and seed-1 concurrency-120 scenarios were
run for T6. Seed 2, three replicas, and hang-rate were deferred until T9.

| Scenario | Before dials | T6 dials | Before 429s | T6 429s | T6 dials/hour |
|---|---:|---:|---:|---:|---|
| Seed 1 / default | 11,446 | 5,969 | 1,102 | 0 | 401–766 |
| Seed 1 / concurrency 120 | 16,560 | 14,498 | 31,547 | 1 | 980–1,499 |

Seed-1 default's pre-T6 values are from [out/after_t5_seed1.json](../out/after_t5_seed1.json);
the concurrency-120 baseline is [out/before_t6_concurrency120.json](../out/before_t6_concurrency120.json).
T6 reports are [out/after_t6_seed1.json](../out/after_t6_seed1.json) and
[out/after_t6_concurrency120.json](../out/after_t6_concurrency120.json).
The concurrency-120 run reduced 429s from 31,547 to 1 while retaining
980–1,499 dials/hour (the baseline ranged about 1,000–1,700). The default
seed-1 run also had zero 429s and zero out-of-window calls, but its throughput
fell materially relative to the prior T5 report; repeats produced 4,698 and
4,906 dials. This is a real unresolved throughput concern, not a successful
no-regression claim. A first run before increasing the T4 dispatch guard had
one late CDR; the final authorized reports have zero out-of-window dials.
Other metrics such as duplicates, post-PTP dials, and end-of-run in-progress
claims remain outside T6 scope and are not represented as fixed.

## T7/T8 combined verification

After both changes, the full test suite passed once (33 tests), followed by
the single requested seed-1 campaign run:
[out/after_t7_t8_seed1.json](../out/after_t7_t8_seed1.json).

| Seed-1 metric | Result |
|---|---:|
| Dials placed | 6,125 |
| `log_lines_with_phone_numbers` | 0 |
| Vendor 429s | 0 |
| Out-of-window dials | 0 |
| Attempts burned without a CDR | 0 |
| Duplicate dials within 10 minutes | 211 |
| Dials after PTP | 57 |
| `in_progress` at campaign snapshot | 165 |

The simulation verifies the requested phone-log metric; its duplicate and
post-PTP counts are not addressed by T7/T8 and remain visible rather than
claimed as fixed. The `in_progress` snapshot is produced by `sim.run_campaign`,
which does not invoke `main.py`'s signal/drain path; the dedicated T8 test
simulates SIGTERM mid-call and verifies that the call completes and queued
work is released to `pending` without a claim owner.

The application drain is configurable (default 660 seconds), but Fargate's
maximum `stopTimeout` is 120 seconds. That platform limit is shorter than the
600-second dial timeout, so the code/test result is not a production guarantee
for calls that exceed the platform's forced-stop window.

## Post-slot dial revalidation follow-up

Saved seed-1 reports locate the first nonzero duplicate/post-PTP counts at T5
(35 / 5), before the candidate commits. T6 then increased them to 152 / 31
and its dispatcher diff removed the prior `pre_dial_allowed()`/lease check
while inserting the vendor-slot wait. T7 is logging-only; the later T8 report
was timing-sensitive and is not evidence that T8 introduced the missing
eligibility check.

Added checks after slot reservation for current lease ownership, PTP/done and
attempt-cap state, and dial cooldown, plus a final calling-window check after
the database read. The new lease, PTP, and cooldown tests each failed before
the fix and pass afterward. The one post-fix seed-1 report is
[out/after_t6_revalidation_seed1.json](../out/after_t6_revalidation_seed1.json):

| Metric | T6 saved seed-1 | Follow-up seed-1 |
|---|---:|---:|
| Duplicate dials within 10 minutes | 152 | 80 |
| Dials after PTP | 31 | 16 |
| Out-of-window dials | 0 | 0 |
| Vendor 429s | 0 | 11 |

The simulator is real-time and timing-sensitive; this single run shows the
specific regression tests pass and reports fewer duplicates/post-PTP dials,
but does not prove a deterministic reduction or zero campaign-level
duplicates. The 11 vendor 429s are recorded rather than hidden.
