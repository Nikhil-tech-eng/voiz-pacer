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