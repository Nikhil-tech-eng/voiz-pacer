# Decisions

## T1 — Hung calls and worker cleanup

Three candidate approaches were considered:

1. **Per-call timeout + `finally` cleanup:** Bound vendor waits and always
   release the local slot and conditional borrower reset, even if the call or
   a store operation raises. This stops worker-pool exhaustion after a hang.
   Trade-off: process crashes still need durable lease recovery.
2. **Lease expiry/reclamation only:** A leased database claim could be reclaimed
   after a process crash or lost worker, but it does not free the in-process
   slot pool promptly for an otherwise alive hung worker.
3. **Both:** Combine per-call timeout cleanup with future lease expiry.
   Trade-off: strongest availability and crash safety, but introduces lease
   design into T1 rather than keeping it small.

**Chosen:** option 1 for T1. A per-call timeout plus `finally` cleanup is the
smallest fix that directly frees local capacity and releases borrowers after
a hung or exceptional call. Lease expiry and atomic cross-pod claiming are
deferred to T2. The in-process slot remains process-local and is not a global
ownership mechanism.

## T2 — Atomic scheduler claim

Three candidate approaches were considered:

1. **Conditional `UPDATE` lease claim:** Each scheduler atomically changes a
   due borrower from claimable to `in_progress`, with `claim_owner` and
   `claim_until`. Only one scheduler wins, and another scheduler can reclaim
   an expired lease. The trade-off is a small schema/lease lifecycle to
   maintain, but it is implementable on both SQLite and Postgres and also
   recovers from process loss.
2. **`SELECT FOR UPDATE SKIP LOCKED`:** Strong row locking and explicit queue
   ownership on Postgres. The trade-off is that it requires a transaction,
   does not run naturally against SQLite, and is not as portable for the
   repository's simulator.
3. **Dispatcher-side dedupe:** Deduplicate queue items or check state at
   dispatch time. The trade-off is that duplicates can already be admitted to
   SQS, across pods, and across scheduler ticks; it cannot prevent the
   duplicate claim itself.

**Chosen:** option 1. A conditional update with a lease is the smallest
cross-pod-safe claim shared by the SQLite simulator and production Postgres.
The scheduler enqueues only rows it won. The dispatcher verifies owner and
lease before dialing. 429 responses return work to the normal pending state
instead of bypassing claims with an ownerless queue item.

## T2 follow-up — lease, 429, and dial-start guard

The 600-second lease and dial timeout were equal, and 429 retries used `now`
instead of retry backoff. Candidate fixes were a longer/renewed lease, normal
backoff, and a shared DB dial timestamp.

**Chosen:** all three, scoped to T2: renew a valid claim before dispatch,
back off 429 retries for 30 minutes, and block a new claim for 600 seconds
after a real dial start. The DB timestamp is shared across pods; 429 clears
it because no CDR exists. This is stronger than in-process dedupe and does
not modify the vendor mock or CDR report.

## T3 — Revalidate borrower state before dialing

The candidate guard is a shared store read/transaction immediately before
vendor invocation. The trade-off is another DB round trip on the hot dial path,
but it removes stale PTP/status/attempt/cooldown state and works across pods.
Dispatcher-only checks would be process-local or stale; scheduler-only checks
remain vulnerable to PTP and cooldown changes after enqueue.

**Chosen:** store-backed pre-dial validation after lease renewal. PTP is checked
and handled independently of the 10-minute dial cooldown. Wrong or expired
claims, done borrowers, attempt-capped borrowers, and recent dial starts are
also rejected before vendor invocation. PTP/done/capped rows are closed so they
do not remain stranded on an active claim.

## T4 — Calling window at dial time

Candidate approaches are checking only in the scheduler, checking only an
hour-based predicate in the dispatcher, or checking exact timezone-aware times
at both boundaries. Scheduler-only checking misses queue delay; hour-only
checking accepts the whole 19:xx hour and ignores exact minutes/seconds.

**Chosen:** exact timezone-aware IST `[08:00:00, 19:00:00)` checking in
`pacer/compliance.py` and immediately before vendor dispatch in
`pacer/dispatcher.py`. Work outside the window is released to pending and
scheduled for 08:00 on the next day through a shared store operation; it does
not increment attempt count or create an attempt row. The dispatcher uses a
5-second vendor API/dispatch allowance so an admitted call cannot become a
post-19:00 CDR after the vendor round trip. This implementation treats call
START, not call END, as the compliance event and records the lender
confirmation requirement in `docs/ASSUMPTIONS.md`.

## T5 — Count only placed call attempts

Candidate approaches are:

1. **Rollback after unplaced outcomes:** Keep the pre-call increment and delete
   or decrement it for 429/own-error/timeout paths. The trade-off is that a
   process crash or partial store failure can leave false state.
2. **Post-outcome accounting:** Increment and insert only after the vendor
   confirms success or an outcome establishes a placed call. It makes store
   state outcome-aware but requires explicit exception handling.
3. **Vendor-acknowledged CDR reconciliation:** Query or reconcile the vendor
   CDR ledger before counting. This is authoritative but cannot be assumed
   real-time or available to every call path.

**Chosen:** option 2 for T5. It avoids false attempts for 429 and
dispatcher-local exceptions, while counting successful, timeout/hang, and
carrier-error outcomes that the vendor ledger establishes as placed calls.

## T6 — Global vendor start-rate limit

Candidate approaches:

1. **Shared rolling-window rows in the database:** Insert and prune start
   timestamps within one transaction. This models the vendor's exact rolling
   window and allows short bursts, but every start adds/deletes a row and
   concurrent pods contend on the shared table.
2. **Shared paced-start row:** Atomically reserve the next start time in one
   shared database row. This is compact, easy to audit, and serializes pod
   reservations; the trade-off is conservative spacing and not refunding a
   reservation if the worker dies before dialing.
3. **Central limiter service:** Pods request permits from a shared service.
   This separates rate policy from the pacer, but adds an operational
   dependency, network hop, and failure mode.

**Chosen:** option 2. A shared `vendor_start_limiter` row is reserved in the
same transaction that validates borrower status, attempt cap, cooldown, and
claim ownership. Reservations are spaced 2.2 seconds apart, slightly slower
than the vendor's 30 starts / 60 seconds. A worker releases its local channel
slot while waiting and checks its lease and the calling window again before
dialing. Successful reservations are not refunded after a crash or local
failure: conservative under-utilization is preferable to a cross-pod burst.
429s still use the existing normal retry backoff; the limiter is intended to
prevent them rather than use 429s as flow control.

## T7 — PII-safe logging

Candidate approaches were: remove borrower context from every log, rely on
code review to prevent PII from being added again, or retain borrower ID for
operations and add handler-level redaction for common phone/INR patterns.
Removing all context makes incident tracing harder; review alone is not a
runtime safeguard; redaction cannot reliably identify arbitrary names.

**Chosen:** keep dispatcher records limited to borrower ID and non-sensitive
status/error type, omit exception bodies and tracebacks that may contain
vendor payloads, and apply a logging filter/formatter that masks 10-digit
numbers and INR amounts. This layers a testable safety net on top of
data-minimizing log statements. The filter does not retroactively clean
existing exports or identify arbitrary name strings.

## T8 — Graceful shutdown and health

Candidate shutdown approaches were immediate cancellation, waiting for all
workers without a deadline, or stopping claims/dequeues and draining active
work to a configurable deadline before releasing queued leases. Immediate
cancellation can interrupt calls; an unbounded wait can prevent task
replacement; bounded draining preserves normal calls but cannot promise
completion after its deadline. For health, a process-only `exit 0` check is
cheap but cannot detect dead workers, while a health endpoint can include
worker liveness and fresh activity.

**Chosen:** use the stop event to stop scheduler claims and dequeuing, allow
active calls to complete for up to 660 seconds by default, then release
unstarted queue items through their database leases. Expose a standard-library
`GET /health` endpoint and make ECS probe it. The health check requires all
worker tasks to be alive and a heartbeat or successful dial within 30 seconds.
Fargate's 120-second maximum stop timeout remains shorter than the app drain
and 600-second dial timeout, so this implementation documents rather than
claims a full production guarantee; safe rollout still needs a compatible
task-draining/lease-handoff strategy.