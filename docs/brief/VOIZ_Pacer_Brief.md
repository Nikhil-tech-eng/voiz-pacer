Platform Engineering Assessment: VOIZ Pacer Incident 

# Platform Engineering Assessment: VOIZ Pacer Incident 

Candidate brief · Nov 26, 2026 · Time: **5 hours** · AI tools allowed 

## The situation 

Predixion AI runs AI voice agents that make collections calls for banks and NBFCs. The **pacer** decides who gets called, when, and how fast. Yesterday a production campaign for a lender went badly wrong: borrowers were called twice, calls went out after 7pm (a regulatory breach), throughput collapsed, and borrower data leaked into logs. 

You are the on-call platform engineer. The campaign is paused. Every paused day loses recovery money, and the lender wants a root-cause analysis (RCA). 

You get `voiz-pacer-candidate.zip` . Start with `INCIDENT.md` , then `README.md` . A simulator replays the whole calling day in about 40 seconds and prints a health report. In production the pacer runs on AWS: ECS Fargate tasks, an SQS dial queue and RDS Postgres. The repo includes the Terraform, the Dockerfile and the container entrypoint exactly as they were deployed. Some symptoms come from the code, some from the infrastructure, and the worst ones from both together. 

## What we are testing 

This is a debugging and judgement exercise, not a build exercise. We want to see how you: 

1. **Frame the problem.** Separate symptoms from causes. Some of what you are told is wrong or irrelevant. Verify before you believe it. 

2. **Diagnose with evidence.** Reproduce the problem, then prove each root cause with a log line, a metric or a failing test. 

3. **Choose between solutions.** Most issues have 2–3 valid fixes. Pick one and defend it. 

4. **Verify.** Show before and after numbers. Make sure your fix holds under conditions you did not tune for. 

5. **Run it in the cloud safely.** Find where the infrastructure causes or amplifies the failure, and fix it: security, secrets, data residency, deploys, scaling and alerting. 

6. **Think past today.** The fix is day 1. Tell us what the pacer must become. 

Page 1 of 4 

Platform Engineering Assessment: VOIZ Pacer Incident 

## Tasks 

### Part A: Diagnose (~1.25 h) 

- Reproduce the incident with the simulator. Record the baseline report. 

- For **every** symptom in `INCIDENT.md` , give the root cause, the evidence, and the file and line. 

- Say which claims in the incident thread are **wrong or misleading** , and how you know. Note: some problems hide behind others and only show up once you fix the first one. Keep re-running. 

- List anything you found that nobody reported. 

### Part B: Fix the code (~1.75 h) 

- Fix the root causes in `pacer/` . Do **not** change `pacer/telephony.py` (the vendor) or `sim/report.py` (the measurement harness). We check this. 

- For **at least two** issues, write down 2–3 candidate fixes, their trade-offs, and why you chose yours. Assume the pacer will run as several pods on AWS, not one process. 

- Add regression tests that fail on the original code and pass on yours. 

- Give a before/after table from the simulator. Use at least 2 seeds and at least one nondefault scenario (e.g. `--replicas 3` , `--hang-rate 0.05` ). 

### Part C: Cloud and infrastructure (~1 h) 

`infra/main.tf` , `Dockerfile` , `.env` and `pacer/main.py` are what ran on 24-Nov. You do not need an AWS account and should not deploy anything. Review and fix them as code. 

- **Connect infra to the incident.** For each infra issue that caused or amplified a symptom (duplicate calls, calls cut off at scale-in, health checks green all day, the 429 storm), explain the interaction. For example: what happens to an SQS message while a 10-minute call is in progress? 

- **Fix and prioritise.** Fix the Terraform and the Dockerfile: network exposure, secrets, data residency, IAM, logging, resilience and deploys. List what you fixed, what you would fix next, and why in that order. 

- **Make shutdown safe.** ECS stops tasks on every deploy and scale-in, and calls last up to 10 minutes. Show how the service drains without dropping calls or stranding borrowers. 

Page 2 of 4 

Platform Engineering Assessment: VOIZ Pacer Incident 

- **Decide how it should scale.** The trunk has 40 licensed channels and the vendor allows 30 call starts a minute. Should this service autoscale, and on what signal? Back it with numbers; simulate with `--concurrency` . 

- **Alerting.** Define 3–5 CloudWatch alarms (metric, threshold, why) that would have paged on-call within 10 minutes of the incident starting. 

- **Cost.** Estimate monthly AWS cost for one lender today and at 5 lakh dials a day. Show your method and assumptions. We care about the method more than the exact rupee figure. 

### Part D: Way forward (~45 min) 

Predixion will run **50 lenders and about 5 lakh dials a day** across many pods and more than one telephony vendor. Write up to 1.5 pages on: 

- What in the current design breaks at that scale, in priority order. 

- Your target pacer design (diagram welcome): state, claiming and leases, rate limits, compliance, multi-tenancy and fairness between lenders. 

- Your target AWS architecture: which managed services, how state and rate limits are shared across pods, multi-AZ and DR within India, and how one lender's data stays isolated from another's. 

- Ops asked for 2× throughput. Using numbers from the simulator, identify the **binding constraint** and explain what actually raises throughput. 

- What you would build in the next 2 weeks versus the next quarter, and which metrics or alerts would have caught this incident within 10 minutes. 

- Open questions for the business or the lender's compliance team that you could not answer alone. 

## Deliverables (one git repo or zip) 

1. `REPORT.md` , at most 6 pages: RCA, options and decisions, before/after results, an infrastructure section (what you changed and why, alarms, cost estimate), and the way forward. 

2. Code, Terraform and Dockerfile changes, plus new tests. Commit history is welcome; we read it. 

3. `AI_LOG.md` : the tools you used, your 3–5 most important prompts, and **at least one place where the AI was wrong or incomplete** and how you caught it. 

Page 3 of 4 

Platform Engineering Assessment: VOIZ Pacer Incident 

4. A 15-minute live walkthrough with our engineers afterwards. Expect us to change a requirement and ask you to reason it through live. 

## Rules 

- Use any AI tools, docs or libraries. We do not penalise AI use. We do penalise conclusions you cannot explain or defend. 

- Stay with the standard library plus pytest unless you justify a dependency. 

- No AWS account is needed. Do not deploy anything or put real credentials anywhere. Static tools ( `terraform validate` , `checkov` , `tfsec` , `hadolint` , `docker build` ) and LocalStack are allowed. Their findings are input to your judgement, not the answer. 

- All data in the repo is synthetic. Treat it as if it were real borrower data anyway. 

- If something is ambiguous, write down the assumption you made and move on. Unstated assumptions cost marks. Clearly stated ones do not. 

- A partial fix you understand beats a full fix you cannot explain. Prioritise. 

## Hints 

- The existing tests all pass. That tells you something. 

- Compare what the pacer **thinks** happened with what the vendor **says** happened. "Raise the concurrency" is a hypothesis. Test it before you accept it. 

- Compliance rules have edge cases. A call that starts at 18:58 and ends at 19:04: is that a breach? Say what you assume, and who should confirm it. 

- Health checks were green all day. Ask what "green" actually measured. 

- Each ECS task reads its own `MAX_CONCURRENCY` . The trunk does not know how many tasks are running. 

Page 4 of 4 

