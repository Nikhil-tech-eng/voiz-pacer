# TASKLIST.md — work through ONE task at a time

Read `AGENTS.md` and `TASK.md` first. Baseline sim reports are in `out/before_*.json`.

## Loop for every task (do not skip)

1. State the task and what you will change. **Stop and wait for human "go"** if it touches design (options needed).
2. Write a regression test that FAILS on the current code. Run it and show the failure.
3. Make the smallest fix. Show the test passing and the full suite passing (`python -m pytest -q`).
4. Re-run the sim: default seed 1 and seed 2, plus `--replicas 3` and `--hang-rate 0.05`.
   Save as `out/after_<task>_<scenario>.json`. Show a before/after table of the relevant metrics.
5. Update `docs/DIAGNOSIS.md` (root cause, file:line, evidence), `docs/RESULTS.md`, `docs/DECISIONS.md` (if options), `docs/ASSUMPTIONS.md` (if any), and append to `AI_LOG.md`.
6. Commit with the given message. Tick the box. **Then STOP and report to the human. Do not start the next task.**

Never edit `pacer/telephony.py` or `sim/report.py`. Do not edit INCIDENT.md or the original README.md.

---

## Phase 0 — Diagnose (no code changes)

- [x] **T0. Map every symptom to root cause + file:line + evidence** in `docs/DIAGNOSIS.md`.
  Cover: duplicates, calls after promise to pay, calls after 19:00, throughput collapse (stuck_in_progress = worker count),
  burned attempts, concurrency 120 claim, GLM latency claim, PII logs, shutdown, health check, RDS exposure, region, log retention.
  Also list: claims in INCIDENT.md that are wrong or misleading, and unreported issues.
  Why do the existing tests pass? (Which behaviours do they not cover? No dispatcher test exists.)
  Commit: `docs: diagnosis of incident symptoms`

## Phase 1 — Code fixes (`pacer/`)

- [x] **T1. Slot leaks and worker death.** Per-job try/except, timeout on vendor calls, release slot and borrower state in `finally`.
  Metric: `stuck_in_progress` should be ~0, dials should not collapse. Test with `--hang-rate 0.05`.
  Options needed (2–3, trade-offs, pick): e.g. per-call timeout vs lease expiry that reclaims stuck rows vs both.
  Commit: `fix(dispatcher): release slots and survive worker errors`

- [x] **T2. Atomic claim to stop duplicates (multi-pod safe).** Two scheduler replicas must never enqueue the same borrower.
  Options needed: e.g. conditional UPDATE claim with lease, SELECT FOR UPDATE SKIP LOCKED equivalent, or dedupe at dispatcher.
  Must hold for `--replicas 3`. Assume pods on AWS, not one process (no in-process locks).
  Metric: `dup_dials_within_10min` should be 0.
  Commit: `fix(scheduler): atomic lease-based claim`

- [x] **T3. Re-check borrower state right before dialing.** Skip if promise-to-pay recorded, status not claimed by me, attempt cap reached, or already done.
  Metric: `dials_after_ptp` should be 0.
  Commit: `fix(dispatcher): re-validate borrower before dial`

- [x] **T4. Calling window at dial time (IST, 08:00–19:00).** Check at dial time, not only at enqueue. Drop or requeue items that miss the window.
  Decide and document in `docs/ASSUMPTIONS.md`: call starting 18:58 and ending 19:04 (default: breach is by call START; confirm with lender compliance).
  Verify with a run that survives until evening (after T1) and with `--concurrency 120` which showed 24 out-of-window dials.
  Metric: `out_of_window_dials` is 0, `latest_dial` before 19:00.
  Commit: `fix(compliance): enforce calling window at dial time`

- [x] **T5. Attempt accounting.** Count an attempt only when the vendor actually placed a call. Not on 429, timeout, or our own error. Compare pacer DB vs vendor CDRs.
  Metric: `attempts_burned_without_dial` is 0, `borrowers_over_attempt_cap` is 0.
  Commit: `fix(dispatcher): count only real dial attempts`

- [x] **T6. Global rate limiter + backoff on 429.** One shared limiter at the vendor cap (30 starts / 60s), not per pod.
  Options needed: token bucket in DB row vs leased "start slots" vs central service; trade-offs for multi-pod.
  Show `--concurrency 120` no longer causes a 429 storm, and that `--replicas 3` stays under the cap.
  Metric: `vendor_429s` near 0.
  Commit: `fix(pacer): global rate limit and 429 backoff`

- [x] **T7. PII in logs.** Log borrower ID only. Never name, phone, or amount. Add a redaction filter in `logging_utils.py` as a safety net.
  Metric: `log_lines_with_phone_numbers` is 0.
  Commit: `fix(logging): remove PII from logs`

- [x] **T8. Graceful shutdown and real health check (`main.py`).** Handle SIGTERM/SIGINT: stop claiming/dequeuing, drain up to configurable 660s, release unstarted leases; health reflects worker liveness and fresh heartbeat/dial.
  Health check must reflect that workers are alive and dialing, not just that the process is up.
  Test: simulate SIGTERM mid-call, assert no dropped calls and no stranded borrowers.
  Commit: `fix(main): graceful drain and meaningful health check`

- [ ] **T9. Re-run everything and hunt hidden issues.** Run all scenarios across at least 3 seeds. Anything new that appeared once earlier bugs were fixed?
  Add to "unreported findings". Build the final before/after table in `docs/RESULTS.md`.
  Commit: `docs: final before/after results`

## Phase 2 — Infrastructure (`infra/main.tf`, `Dockerfile`, `.env`)

For each: explain which symptom it caused or amplified, fix it, list in order of priority.

- [x] **I1. RDS exposure:** public access, open security group, no private subnets. Allow only the ECS task SG on 5432.
- [x] **I2. Secrets:** anything in `.env`, task env vars, or Terraform in plaintext. Move to Secrets Manager/SSM references.
- [x] **I3. Data residency:** region and any non-India resources. Pin to ap-south-1 (confirm requirement with compliance).
- [x] **I4. SQS:** visibility timeout vs a 10-minute call (cause of redelivery/duplicates), DLQ, redrive policy, retention.
- [ ] **I5. ECS:** `stopTimeout` (max 120s on Fargate vs 10-minute calls: explain and design the drain accordingly), deployment settings, health check, autoscaling signal.
  Decide whether to autoscale at all given 40 channels and a 30 starts/min cap. Back with `--concurrency` sim numbers.
- [ ] **I6. Dockerfile:** exec-form CMD so SIGTERM reaches Python, non-root user, pinned base image, tzdata for zoneinfo, `.dockerignore`.
- [x] **I7. IAM:** least privilege for task role and execution role. Remove wildcards.
- [x] **I8. Logging:** CloudWatch log group retention, encryption. Log lines contain no PII.
- [x] **I9. Alarms:** define 3–5 CloudWatch alarms (metric, threshold, why) that would page within 10 minutes of the incident.
- [x]  **I10. Cost:** monthly estimate for one lender today and for 5 lakh dials/day. Show method and assumptions.
  Run `terraform fmt/validate`, `tfsec`/`checkov`, `hadolint` if available. Treat findings as input, not the answer.
  Commit per item: `fix(infra): <what>`

## Phase 3 — Writeup

- [ ] **D1. `REPORT.md` (max 6 pages):** RCA, options and decisions, before/after, infra changes, alarms, cost, way forward.
- [ ] **D2. Way forward (up to 1.5 pages):** what breaks at 50 lenders / 5 lakh dials, target design, target AWS architecture,
  binding constraint for "2x throughput", 2 weeks vs quarter, open questions for business/compliance.
- [ ] **D3. `AI_LOG.md`:** tools, 3–5 key prompts, at least one place the AI was wrong or incomplete and how it was caught.
- [ ] **D4. `docs/WALKTHROUGH.md`:** notes for the live 15-minute session (be ready to change a requirement and reason live).
