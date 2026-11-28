# INC-2411 VOIZ Pacer Incident Report

## 1. Summary

Campaign safety failed because scheduler work was claimed without atomic ownership, slots and borrower state leaked on hangs, PTP/dial-time state was not revalidated, late work could dial outside 08:00-19:00 IST, and attempts were recorded before vendor placement. Worker pools could exceed the vendor cap, while shutdown and health signals did not reflect usable dialing capacity.

Implemented fixes add atomic DB leases, timeout/`finally` cleanup, dial-time PTP/window checks, post-outcome attempt accounting, a shared paced vendor limiter, PII-safe logging, and bounded shutdown/health behavior. Infrastructure now uses private RDS, Secrets Manager, `ap-south-1`, longer queue visibility, least-privilege IAM, log encryption/retention, and ECS task protection settings.

The campaign is not demonstrated safe for zero-duplicate, zero-post-PTP operation. Final seed 1 at commit 4a602cd had 4,031 dials, 0 duplicates, 0 dials after PTP, 1 out-of-window dial, and 69 vendor 429s. 38 tests pass. `terraform validate` passed (Terraform v1.17.2, AWS provider 6.74.0); `docker build` not run (Docker daemon unavailable). Fargate's 120-second stop timeout remains shorter than calls.

## 2. RCA by incident symptom

| Symptom | Root cause | Evidence / location |
|---|---|---|
| Duplicate calls, including after PTP | `fetch_due()` returned the same pending row repeatedly, and the dispatcher lacked atomic ownership and PTP guards. | [pacer/store.py](pacer/store.py:77), [pacer/scheduler.py](pacer/scheduler.py:38), [pacer/dispatcher.py](pacer/dispatcher.py:22). One-scheduler baseline: 63 duplicates. |
| Calls at 19:20 / 19:41 | Compliance was checked only at enqueue; the hour predicate accepted 19:xx. | [pacer/scheduler.py](pacer/scheduler.py:34), [pacer/compliance.py](pacer/compliance.py:7). `before_conc120.json`: 24 out-of-window dials, latest 19:58:47. |
| Throughput collapse; restart recovered temporarily | Hung calls escaped cleanup, leaving local slots and DB borrowers in use. | [pacer/dispatcher.py](pacer/dispatcher.py:31), [pacer/slots.py](pacer/slots.py:8). Baseline stuck: 40 standard, 112 at concurrency 120. |
| 3/3 attempts with 0-1 rings | Attempts and rows were written before vendor placement, so 429/local failures created false attempts. | [pacer/dispatcher.py](pacer/dispatcher.py:33), [pacer/telephony.py](pacer/telephony.py:9). Baseline burned: 2305 at 120, 785 in `before.json`. |
| PII in log export | Dispatcher emitted name, phone, and amount; logging had no runtime filter. | [pacer/dispatcher.py](pacer/dispatcher.py:37), [pacer/logging_utils.py](pacer/logging_utils.py:5). Final runs: 0 phone-bearing lines. |
| ECS 2 -> 6 -> 2, calls cut around 18:00 | CPU scaling changed channel count but ignored active calls and the vendor cap; no shutdown-aware state. | [infra/main.tf](infra/main.tf:162), [infra/main.tf](infra/main.tf:116), [pacer/main.py](pacer/main.py:20). |
| Health green all day | ECS ran `exit 0`; it did not test workers or dialing. | [infra/main.tf](infra/main.tf:125); now application `/health`. |
| RDS internet exposure | RDS was public and PostgreSQL ingress was `0.0.0.0/0`. | Prior [infra/main.tf](infra/main.tf:38), now private ECS-SG-only RDS. |
| Region / log cost | Resources were in `us-east-1`; no India residency evidence existed; CloudWatch retention was unbounded. | Prior [infra/main.tf](infra/main.tf:15), [infra/main.tf](infra/main.tf:68). Fixed to `ap-south-1`, 30-day encrypted retention. |

## 3. Misleading thread claims

- **“Queue is full and nothing is stuck in the DB”:** false as descriptions are not mutually exclusive. Baselines simultaneously have queue pressure and stuck `in_progress` rows.
- **GLM latency caused the 10:15 scale-out:** no. Scale-out is reported around 10:15 and GLM p95 around 10:30; the pacer dispatch path does not call GLM/LLM. Correlation is not dependency evidence.
- **“Raise max_concurrency to 120”:** partial truth, not a fix. Hour-8 dials rose 795 to 1,633, but baseline also recorded 9,090 429s and 24 out-of-window dials.
- **“Health checks green”:** green meant only a container command returned success, not dial or worker health.
- Restart recovery and 18:00 cutoffs remain observations without production task/slot/DB telemetry.

## 4. Options and decisions

### T1 - hung calls

1. **Per-call timeout + `finally` cleanup:** chosen; frees process slots and resets owned borrowers.
2. **Lease expiry only:** recovers lost pods later, but leaves a live hung worker pool exhausted.
3. **Both:** strongest, but durable cross-pod reclaim belongs to T2.

### T2 - duplicate claim

1. **Conditional `UPDATE` lease:** chosen. A DB transaction gives owner/expiry, and expired work is reclaimable across pods and in SQLite/Postgres.
2. **`SELECT FOR UPDATE SKIP LOCKED`:** strong in Postgres, but transaction-specific and non-portable to SQLite.
3. **Dispatcher dedupe:** cannot prevent duplicate queue entries or broker redelivery.

Lease renewal, 429 backoff, and a 600-second shared dial-start guard were added as T2 follow-up.

### T6 - vendor start limit

1. **Paced shared DB row:** chosen. Atomic 2.2-second reservations serialize pods and are auditable.
2. **Rolling-window DB log:** exact but more rows, pruning, and contention.
3. **Central limiter service:** isolates policy but adds a network dependency and failure mode.

The paced row intentionally underuses the cap and is not refunded after a crash/local failure.

## 5. Before / after simulation

Seed 1 baseline is the independent `out/before.json` rerun.

| Scenario | Dials | 429s | Duplicates | Dials after PTP | Stuck | Burned attempts | Out of window | Phone-log lines |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Seed 1 before | 10624 | 803 | 77 | 16 | 645 | 785 | 1098 | 11427 |
| Seed 1 final (commit 4a602cd) | 4031 | 69 | 0 | 0 | 5 | 0 | 1 | 0 |
| Seed 2 before | 2041 | 255 | 190 | 246 | 40 | 158 | 0 | 4297 |
| Seed 2 final | 7810 | 0 | 59 | 17 | 156 | 0 | 0 | 0 |
| 3 replicas before | 1582 | 35 | 40 | 144 | 40 | 35 | 0 | 3159 |
| 3 replicas final | 7281 | 1 | 78 | 20 | 519 | 0 | 0 | 0 |
| Hang 0.05 before | 567 | 168 | 36 | 14 | 40 | 159 | 0 | 1262 |
| Hang 0.05 final | 6056 | 0 | 200 | 42 | 109 | 0 | 0 | 0 |
| Concurrency 120 before | 5287 | 9090 | 516 | 196 | 112 | 2305 | 24 | 19544 |
| Concurrency 120 final | 14856 | 31 | 127 | 48 | 105 | 0 | 2 | 0 |
| Concurrency 80 final | 14043 | 3 | 31 | 10 | 1 | 0 | 0 | 0 |

No concurrency-80 baseline JSON exists, so it is final-only. Real-time simulator timing varies.

## 6. Infrastructure

### Infra to incident interaction

- SQS visibility timeout vs a 10-minute call: the 60-second visibility timeout allowed a message to reappear while the call was active, producing duplicate call work.
- `stopTimeout` max 120 seconds vs long calls: scale-in could cut calls that run longer than 120 seconds because the application drain and forced-stop limit do not align.
- Health check `exit 0`: the ECS health check stayed green because it measured container process success, not worker or dialing health.
- Per-task `MAX_CONCURRENCY` vs the shared 40-channel trunk: independent task/channel pools could collectively drive starts past the vendor's 30-starts-per-minute trunk cap and create a 429 storm.
- CPU autoscaling 2 to 6: more schedulers and workers increased duplicate claim/dispatch opportunities and 429 pressure, while scale-in could cut calls.

**Fixed, in priority order:** RDS is private and ECS-SG-only on 5432; credentials moved to AWS-managed RDS Secrets Manager and a dedicated vendor secret; resources are pinned to `ap-south-1`; SQS visibility is 900 seconds with a DLQ, 4-day queue retention, and 14-day DLQ retention; wildcard IAM is replaced with queue/task and secret/execution permissions; CloudWatch logs use 30-day retention and a rotating KMS key; ECS is fixed at two tasks, removes CPU autoscaling, uses deployment rollback and application health, and sets `stopTimeout = 120`.

**Next:** integrate RDS/SQS deployment (source currently uses SQLite/in-memory stand-ins), populate the vendor secret outside source control, enable ECS task protection or durable active-call handoff, parameterize ECR, and validate residency/backup/DR with compliance.

**Shutdown:** stop scheduler claims and dequeueing on SIGTERM, drain active calls up to 660 seconds by default, and release unstarted queue items/leases. Fargate cannot guarantee this: 120 seconds is below the 600-second dial timeout.

**Scaling:** fixed at two for today is safer than CPU/channel scale-out. Scale fixed task count only on sustained queue age/backlog or missing capacity, retaining at least two independent tasks and no more than 40 channels per task. The vendor cap remains 30 starts/minute and must be globally limited. At mean 123.2-second occupancy, 40 channels imply about 713 concurrent calls when spread; 5 lakh dials/day capacity candidates are 18-24 tasks.

**CloudWatch alarms:**

| Alarm | Threshold | Why |
|---|---|---|
| Oldest SQS message | >300 seconds for 1 minute | Backlog/stalled dispatch within 5 minutes. |
| DLQ visible | >0 for 1 minute | Repeated borrower failures/redelivery. |
| ECS running tasks | `<2` for 2 minutes | Redundancy/scale-in loss. |
| RDS CPU | >80% average for 2 minutes | Shared lease/claim database contention. |

**Cost:** planning estimates for `ap-south-1`, excluding tax, discounts, NAT, SIP/vendor, I/O growth, and negotiated rates. Today: two 0.25-vCPU/0.5-GiB Fargate tasks, db.t3.micro RDS, 20 GB, 5 GB log ingestion, and 30-day retention: **$55-$80/month**. At 5 lakh dials/day: 15 million starts/month and mean 123.2-second occupancy; 18-24 tasks plus larger RDS/storage/SQS/log/KMS/ECR: **$450-$750/month**. Actual call SLA, DB size, NAT, trunks, and log volume can change this.

## 7. Way forward

**Break risks, priority order:** 1) shared ownership/lease recovery; 2) exact vendor/start compliance and global permits; 3) PTP/post-dial state and CDR reconciliation; 4) shutdown/broker visibility; 5) RDS availability, per-lender isolation, cross-AZ/region recovery; 6) fairness and per-lender quotas; 7) telemetry/alerting; 8) audit retention/export controls.

**Target pacer:** managed DB/queue state; atomic conditional claims with owner/task generation and renew/reclaim; a shared transactional limiter; immutable CDR reconciliation and attempt events; dial-time timezone/window validation; terminal PTP/done/capped state; per-lender quotas/fairness; idempotency keys and fencing tokens; bounded workers and per-job cleanup.

**Target AWS:** ECS/Fargate in `ap-south-1`, private Multi-AZ subnets and RDS Multi-AZ, SQS, Secrets Manager, KMS, CloudWatch and tracing. Separate queues or tenant keys/quotas and database isolation per lender; regional backups and a tested India-region DR runbook. Cross-region replication needs legal/resident approval.

**Throughput constraint:** 40 local channels are not the only limit. The mean-occupancy estimate is about 1,169 starts/hour before overhead, while vendor cap is 1,800/hour. The concurrency runs show:

- 40: baseline hour-8 795 dials; seed final 524-596.
- 80: 14,043 dials, 3 429s, 0 out-of-window final.
- 120: baseline hour-8 1,633 dials, 9,090 429s; final 14,856 dials, 31 429s.

The binding constraint for "2x throughput" is aggregate vendor starts plus shared DB/slot health, not local concurrency alone.

**Two weeks:** close campaign safety gaps, repeat 3+ seeds, eliminate remaining duplicates/PTP dials, prove CDR reconciliation, and run a controlled small-volume lender pilot behind a kill switch. Add backlog, 429, out-of-window, lease, stuck worker, PTP, and drain metrics/alarms. Complete infra integration, secrets, task protection, and static validation.

**Next quarter:** 50-lender productization, per-lender tenancy, fairness/quota controls, vendor adapters, Multi-AZ/DR tests, regional backups, continuous compliance tests/CDR audit, and capacity models from real call durations.

**Open compliance questions:** Is 18:58-to-19:04 allowed based on call start, or prohibited on call end? We assume start-time control; lender/compliance must confirm. Also confirm PTP terminality, region/backup/log location, 600-second cooldown, and what counts as an actual/abandoned attempt.

## 8. Known limitations

- One out-of-window dial remains: the seed-1 CDR starts at 19:00:01.822. The simulator runs at 1200x, so a small real delay between the dial-time window check and vendor invocation becomes minutes of simulated time. The next step is an 18:55 start buffer and confirmation of the 18:58-start/19:04-end rule with the lender's compliance team.
- About 69 429s remain: the shared limiter currently reserves starts 2.2 seconds apart, which is conservative but can still drift from the vendor's rolling-window behavior.
- Seed-1 dials fell after T6, from 11,446 to about 5,000; this late throughput collapse was not investigated further.
- A second attempt at fixing the late dial made out-of-window dials worse (1 to 2) and was reverted.
- The DB-row limiter will not hold at 50 lenders because one singleton row creates a central serialisation and contention point for all tenants.
