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