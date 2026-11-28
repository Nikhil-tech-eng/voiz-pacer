# AGENTS.md — Rules for AI agents working in this repo

Context: this is the VOIZ Pacer incident assessment (INC-2411). Read `TASK.md` for the full brief,
then `INCIDENT.md` and `README.md`. The human owner must be able to explain and defend every change,
so work in small, reviewable steps.

## Hard boundaries (never violate)

1. **Never edit `pacer/telephony.py`** (the vendor mock). It behaves like the real vendor API.
2. **Never edit `sim/report.py`** (the measurement harness).
3. `sim/run_campaign.py` may only get new flags or instrumentation. Do not change its scenario logic.
4. No real credentials, API keys, or secrets anywhere (code, Terraform, `.env`, docs, prompts).
5. Do not deploy anything or call AWS. Infra is reviewed as code only.
6. Standard library + pytest only. Any new dependency needs a written justification in `docs/DECISIONS.md`.

## Workflow

1. **Diagnose before editing.** For each symptom, report root cause, `file:line`, and evidence
   (log line, metric, sim number, or failing test). Write findings to `docs/DIAGNOSIS.md`. Wait for approval before changing code.
2. **Reproduce first.** Run `python -m sim.run_campaign --json out/before.json` on the untouched code and keep the output.
3. **Evidence over belief.** Treat claims in `INCIDENT.md` as hypotheses. Compare what the pacer *thinks*
   happened (DB) with what the vendor *says* happened (CDRs in the report).
4. **Test first.** Every fix gets a regression test that **fails on the original code and passes on the fix**.
   Confirm the failure (e.g. `git stash` the fix, run the test) and record it.
5. **One fix per commit.** Tests must pass before each commit. Message format: `fix(area): what and why`.
6. **Re-run the sim after every fix.** Some problems only appear after the first one is fixed.
7. **Verify across conditions**: at least 2 seeds and one non-default scenario
   (`--replicas 3`, `--hang-rate 0.05`, `--concurrency N`). Save JSON to `out/`.
8. **Options for key issues.** For at least two issues, record 2–3 candidate fixes with trade-offs and the
   chosen one in `docs/DECISIONS.md`. Assume the pacer runs as **several pods on AWS**, not one process.

## Engineering rules

- Must be correct with N replicas: no in-process-only locks or state for anything that must be global
  (claiming borrowers, rate limits, attempt counts). Prefer atomic DB operations (claim with a lease, conditional UPDATE).
- Check the calling window (08:00–19:00 IST) **at dial time**, not only at enqueue time. Use timezone-aware times.
- Count an attempt only when the vendor actually placed a call, never on 429, timeout, or our own error.
- Workers must survive exceptions (per-job try/except), use timeouts on vendor calls, and release slots in `finally`.
- Rate limit globally to the vendor cap (30 starts / 60s), not per pod. More concurrency is not more throughput.
- Graceful shutdown: handle SIGTERM, stop claiming, drain in-flight calls, release unstarted work.
- Logs: borrower ID only. Never log names, phone numbers, or amounts.

## Documentation duties

- Append an entry to `AI_LOG.md` after every task (prompt, output, what was changed or rejected,
  and any place the AI was wrong or incomplete and how it was caught).
- Record every judgement call in `docs/ASSUMPTIONS.md` (e.g. the 18:58→19:04 call, promise-to-pay handling).
- Keep `	docs/DIAGNOSIS.md`, `docs/DECISIONS.md`, `docs/RESULTS.md` current. They feed `docs/REPORT.md` (max 6 pages).

## When unsure

Write the assumption down, pick the safer option for borrowers and compliance, and flag it for human review.
Prefer a partial fix that is understood over a full fix that is not.
