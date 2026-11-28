# TASK.md — VOIZ Pacer Incident (INC-2411)

Platform Engineering Assessment. Time: **5 hours** (+30 min packaging). AI tools allowed; conclusions must be explainable and defensible.
All data is synthetic, but treat it as real borrower data.

## Situation

The pacer decides who gets called, when, and how fast in outbound collections campaigns run by an AI voice agent.
On 24-Nov a Lender A campaign failed: duplicate calls, calls after 19:00 (RBI breach), throughput collapse, PII in logs.
Campaign is paused. Lender wants an RCA in 48h. CEO wants it back on safely and wants a plan for 50 lenders.

Architecture: borrowers DB -> Scheduler (x2 replicas, every 60s, batch 200) -> queue -> Dispatcher workers (x40, 1 slot = 1 SIP channel) -> vendor (max 30 starts / 60s).
Prod: queue = SQS, DB = RDS Postgres, runtime = ECS Fargate (see `infra/`).

## What is graded

1. Frame the problem: separate symptoms from causes; some reported claims are wrong or irrelevant.
2. Diagnose with evidence: log line, metric, or failing test per root cause.
3. Choose between solutions: 2–3 options with trade-offs, pick and defend.
4. Verify: before/after numbers, robust beyond the tuned conditions.
5. Run it in the cloud safely: security, secrets, residency, deploys, scaling, alerting.
6. Think past today: what the pacer must become.

## Rules

- Do NOT change `pacer/telephony.py` or `sim/report.py` (checked). `sim/run_campaign.py`: flags/instrumentation only.
- Standard library + pytest unless justified.
- No AWS account, no deploys, no real credentials. Static tools allowed: terraform validate, checkov, tfsec, hadolint, docker build, LocalStack.
- State every assumption. Unstated assumptions cost marks.
- Partial fix you understand > full fix you cannot explain.

## Checklist

### Part A — Diagnose (~1.25 h)
- [ ] Reproduce with simulator; save baseline (`python -m sim.run_campaign --json out/before.json`)
- [ ] Every INCIDENT.md symptom: root cause + evidence + file:line
- [ ] List claims in the thread that are wrong/misleading, and how I know
- [ ] List unreported findings
- [ ] Keep re-running: problems hide behind others

Symptoms to cover: duplicate calls (incl. right after promise to pay) · calls at 19:20/19:41 · dials collapse, restart helps ~2h ·
3/3 attempts with 0–1 rings · "raise max_concurrency to 120" · "GLM/LLM latency" · PII in logs · ECS 2→6→2 and calls cut at ~18:00 ·
health checks green all day · RDS reachable from internet · which AWS region · CloudWatch log cost growing.

### Part B — Fix the code (~1.75 h)
- [ ] Fix root causes in `pacer/`
- [ ] 2–3 candidate fixes + trade-offs for at least 2 issues (assume multi-pod)
- [ ] Regression tests that FAIL on original code, PASS on fix
- [ ] Before/after table: >= 2 seeds and >= 1 non-default scenario (`--replicas 3`, `--hang-rate 0.05`)

### Part C — Cloud and infra (~1 h)
- [ ] Link each infra issue to a symptom (e.g. SQS message during a 10-min call -> visibility timeout -> duplicates)
- [ ] Fix Terraform + Dockerfile: network exposure, secrets, data residency, IAM, logging, resilience, deploys; list what's fixed, what's next, and why in that order
- [ ] Safe shutdown: drain without dropping calls or stranding borrowers (SIGTERM, stopTimeout, exec-form CMD, lease release)
- [ ] Scaling: should it autoscale, on what signal? Back with numbers via `--concurrency` (40 channels, 30 starts/min)
- [ ] 3–5 CloudWatch alarms (metric, threshold, why) that page within 10 min of incident start
- [ ] Cost: monthly AWS estimate for one lender today and at 5 lakh dials/day; show method + assumptions

### Part D — Way forward (~45 min, up to 1.5 pages)
- [ ] What breaks at 50 lenders / 5 lakh dials a day / many pods / multiple vendors, in priority order
- [ ] Target pacer design: state, claiming and leases, rate limits, compliance, multi-tenancy, fairness
- [ ] Target AWS architecture: managed services, shared state and rate limits, multi-AZ + DR in India, per-lender data isolation
- [ ] "2x throughput": binding constraint from sim numbers, and what actually raises throughput
- [ ] 2 weeks vs next quarter; metrics/alerts that would have caught this in 10 min
- [ ] Open questions for business / lender compliance

## Hints from the brief

- Existing tests all pass. That tells you something (they test the wrong things).
- Compare what the pacer *thinks* happened vs what the vendor *says* happened.
- "Raise the concurrency" is a hypothesis: test it.
- Compliance edge case: call starts 18:58, ends 19:04. Breach? State the assumption, name who confirms.
- Health checks green: what did "green" actually measure?
- Each ECS task reads its own `MAX_CONCURRENCY`; the trunk doesn't know how many tasks run.

## Deliverables (one git repo or zip)

1. `REPORT.md` (max 6 pages): RCA, options and decisions, before/after results, infra section (changes, alarms, cost), way forward.
2. Code, Terraform, Dockerfile changes + new tests. Commit history is read.
3. `AI_LOG.md`: tools used, 3–5 most important prompts, and at least one place the AI was wrong/incomplete and how I caught it.
4. Live 15-minute walkthrough (they will change a requirement and ask me to reason live).
5. Possibly also (from the logistics email, confirm with organisers): README with setup/run steps, and a 5-minute walkthrough video.

## Supporting docs I maintain

`docs/DIAGNOSIS.md` · `docs/DECISIONS.md` · `docs/ASSUMPTIONS.md` · `docs/RESULTS.md` · `AI_LOG.md` · `docs/WALKTHROUGH.md`
