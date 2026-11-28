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