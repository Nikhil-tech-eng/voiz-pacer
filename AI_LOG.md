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