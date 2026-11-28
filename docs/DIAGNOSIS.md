# INC-2411 Diagnosis

## Baseline evidence

The untouched campaign was run with `python -m sim.run_campaign --json out/before.json`.
The saved report is [out/before.json](../out/before.json).

| Metric | Untouched baseline |
|---|---:|
| Dials placed | 2152 |
| 429 responses | 52 |
| PTP calls | 282 |
| Duplicates within 10 minutes | 106 |
| Stuck `in_progress` borrowers | 40 |
| Attempts burned without a dial | 44 |
| Borrowers over attempt cap | 252 |
| Out-of-window dials | 0 (default run stops before evening) |
| Log lines containing phone numbers | 4316 |

The default simulator reports 0 out-of-window dials because its latest dial was
17:45:55. The existing `--concurrency 120` baseline proves the compliance bug:
[out/before_conc120.json](../out/before_conc120.json) recorded 24 out-of-window
dials and a latest dial of 19:58:47.

## Symptom-to-cause map

| Symptom / claim | Root cause | Evidence |
|---|---|---|
| Three borrowers called twice within minutes | Scheduler replicas both select the same pending borrower; `fetch_due()` has no conditional/lease claim. The dispatcher only checks the already-fetched status and performs no atomic claim. | [pacer/store.py](../pacer/store.py:77) selects due rows without changing ownership. [pacer/store.py](../pacer/store.py:87) marks progress independently. [pacer/scheduler.py](../pacer/scheduler.py:38) enqueues every returned borrower. [pacer/dispatcher.py](../pacer/dispatcher.py:28) is an observed status check, not an atomic claim. Baseline: 106 duplicates in 10 minutes. |
| A borrower is called again immediately after promise to pay | The dispatcher does not re-read or revalidate PTP state at dial time. PTP is represented only as a call outcome; no PTP guard prevents a second queued item from dialing. | [pacer/dispatcher.py](../pacer/dispatcher.py:22) fetches the borrower but only rejects `status == "in_progress"`; [pacer/store.py](../pacer/store.py:115) schedules retry without PTP-specific quarantine. Baseline: 282 PTP-follow-up dials. |
| Calls at 19:20 and 19:41 | Enqueue-time window checking is insufficient, and the hour comparison is inclusive at 19:00. A queued item can dial after the window is closed. The conc120 run demonstrates this once throughput is sustained. | [pacer/scheduler.py](../pacer/scheduler.py:34) checks only when a scheduler tick runs. [pacer/compliance.py](../pacer/compliance.py:7) uses `now.hour <= window_end.hour`, which accepts every minute of 19:00. [pacer/dispatcher.py](../pacer/dispatcher.py) has no dial-time check. Conc120 baseline: 24 out-of-window dials, latest 19:58:47. |
| Dials/hour fall off a cliff; queue full and 40 rows stuck | Hung/unhandled work does not release the slot or reset borrower state. Workers can also die on `TimeoutError`; `worker()` catches exceptions only around `handle()` and no `finally` exists. `in_progress` rows therefore remain stuck and the 40-slot pool is exhausted. | [pacer/dispatcher.py](../pacer/dispatcher.py:31) acquires a slot, [pacer/dispatcher.py](../pacer/dispatcher.py:45) and [pacer/dispatcher.py](../pacer/dispatcher.py:51) only release on selected paths, while [pacer/dispatcher.py](../pacer/dispatcher.py:81) logs an unhandled exception without cleanup. [pacer/telephony.py](../pacer/telephony.py:45) can hang for 3600 simulated seconds. Baseline: exactly 40 stuck rows and throughput falling from 637/hour at 08:00 to 0 at 18:00. |
| Restart recovers for roughly two hours, then dies again | Restart recreates process-local slot state and releases no durable borrower claims/leases. It temporarily removes stuck state, but the same hung-worker path recreates it until capacity is exhausted. | [pacer/main.py](../pacer/main.py:21) constructs a new process-local slot pool; [pacer/slots.py](../pacer/slots.py:13) stores `in_use` only in memory. Baseline pattern and the 40 stuck rows reproduce the restart cycle. |
| Borrowers show 3/3 attempts despite 0–1 rings | Attempt count and attempt-row insertion occur before the vendor call and before vendor acceptance. 429 responses and our own failures therefore burn DB attempts even though no CDR was created. | [pacer/dispatcher.py](../pacer/dispatcher.py:34) increments attempts, [pacer/dispatcher.py](../pacer/dispatcher.py:37) creates the attempt row, and only later calls the vendor at [pacer/dispatcher.py](../pacer/dispatcher.py:39). Vendor 429 semantics are defined at [pacer/telephony.py](../pacer/telephony.py:9). Baseline: 44 burned attempts and 252 borrowers over the attempt cap. |
| GLM/LLM latency is causing lost throughput | There is no GLM call in the pacer path; the measured block occurs in slot/telephony/worker and DB state. Vendor 429, hangs, PII-heavy logging, and worker-state collapse are direct capacity factors. | [pacer/dispatcher.py](../pacer/dispatcher.py) calls only `MockTelephony.dial()` after slot acquisition. Langfuse timing is not evidence of the pacer's dial throughput bottleneck. |
| "Raise max_concurrency to 120" | False as a safety fix. It raises only one pod's in-process channel count and not the vendor-wide start rate. It drives more 429 storms and more out-of-window dials. | [pacer/config.py](../pacer/config.py:13) defines channels; [pacer/main.py](../pacer/main.py:21) reads a pod-local environment setting. [pacer/telephony.py](../pacer/telephony.py:9) enforces a shared 30-start/60-second vendor cap. Conc120: 5287 dials, 9090 429s, 24 out-of-window dials, 2305 burned attempts, 19544 phone-bearing log lines. |
| PII appeared in the lender audit export | Dispatcher logging records name, phone, and amount; all messages are exported to CloudWatch and no redaction/filter exists. | [pacer/dispatcher.py](../pacer/dispatcher.py:37) logs all PII fields; [pacer/dispatcher.py](../pacer/dispatcher.py:53) and [pacer/dispatcher.py](../pacer/dispatcher.py:61) add phone/outcome fields. [pacer/logging_utils.py](../pacer/logging_utils.py:9) has no redaction. Baseline: 4316 log lines with phone numbers. [logs/pacer.log](../logs/pacer.log:3) contains the reported pattern. |
| ECS 2→6→2 tasks and health stayed green | CPU is the autoscaling signal, but it does not measure vendor starts or usable slots. Health always returns success because ECS has no application probe. Scaling therefore cannot prove dial capacity and scale-in can strand in-flight work. | [infra/main.tf](../infra/main.tf:162) scales from CPU; [infra/main.tf](../infra/main.tf:116) sets 30-second stop timeout and [infra/main.tf](../infra/main.tf:123) has `exit 0` as the health check. [pacer/main.py](../pacer/main.py) has no signal handler or drain state. |
| 30+ calls cut off around 18:00 | ECS stop/shutdown behavior has no 10-minute call drain. A 30-second task stop timeout is incompatible with calls that may last minutes, and deployment scale-in also lacks an application-level graceful drain. | [infra/main.tf](../infra/main.tf:116) is 30 seconds. [pacer/telephony.py](../pacer/telephony.py:37) permits calls lasting 120–360 seconds, and worse hangs may last 3600 simulated seconds. [pacer/main.py](../pacer/main.py) never handles SIGTERM. |
| RDS reachable from public internet | Database SG opens PostgreSQL to `0.0.0.0/0`, and RDS is explicitly public. | [infra/main.tf](../infra/main.tf:38) opens 5432 to all IPv4; [infra/main.tf](../infra/main.tf:58) sets `publicly_accessible = true`. |
| Which AWS region / data residency | The deployed provider and task resources are pinned to `us-east-1` in the reviewed configuration. This is not evidence that the lender's India-only requirement is met. | [infra/main.tf](../infra/main.tf:15), [infra/main.tf](../infra/main.tf:104), and [infra/main.tf](../infra/main.tf:132) use `us-east-1`; no India-specific region or backup policy is present. |
| CloudWatch log cost growing | The log group has no retention, so CloudWatch keeps an unbounded line history. PII-heavy per-call logs multiply the bill. | [infra/main.tf](../infra/main.tf:68) defines the log group with no `retention_in_days`; [pacer/dispatcher.py](../pacer/dispatcher.py:37) emits multiple PII-bearing lines per call. |

## Wrong or misleading INCIDENT.md claims

1. **“The queue is full and nothing is stuck in the DB.”** The baseline queue is
   large, but 40 borrowers are also stuck in `in_progress`. This is both queue
   and durable-state evidence, not an exclusive "nothing is stuck" state.
2. **Restart helped for about two hours.** This is consistent with recreating
   process-local slots, but it is not a cure. The same unhandled/hung paths
   recreate stuck state; the code has no durable lease recovery.
3. **The Langfuse GLM latency caused lost throughput.** Not supported by the
   call path or baseline. The Pacer has no GLM integration. The binding issue
   is worker/slot and vendor-capacity behavior.
4. **More concurrency means more throughput.** Only below the 30-starts/60-second
   vendor binding; the conc120 baseline instead produced 9090 429s and did not
   yield compliant throughput.
5. **Calls being cut around 18:00 prove a workday/compliance bug.** The
   18:00 cutoff likely combines autoscaling scale-in and 30-second ECS stopping
   with long calls. It is not evidence of an application calling-window bug
   alone.
6. **Health checks green proves dialing is healthy.** The ECS probe executes
   `exit 0` unconditionally, so it measures container existence only.

## Unreported findings

- **Worker exceptions are swallowed at the worker level** but borrower state and
  slots are not released.
- **There is no SQS receive/delete acknowledgement or lease model** in the
  stand-in queue implementation; production SQS at 60-second visibility is
  much shorter than an up-to-10-minute call and can create redeliveries.
- **Scheduler replicas have no atomic claim or deduplication key** beyond the
  shared status read, so N-replicas remains unsafe.
- **Call counting differs between Pacer DB and vendor CDRs**: Pacer attempts
  are incremented before the vendor accepts the call.
- **The compliance check has an off-by-one-hour bug**: it accepts 19:xx rather
  than only start times up to 19:00:00.
- **Each ECS task reads its own `MAX_CONCURRENCY`** and CPU-based scaling can
  change the effective number of channels without a global trunk budget.
- **RDS has no encryption, Multi-AZ, backups, private subnets, or deletion
  protection** in the reviewed Terraform.
- **Secrets are plaintext in Terraform task environment variables**, and the
  task/execution IAM role grants `*` on `*`.
- **No log encryption or retention is defined**, and no log exclusion/PII filter
  exists.
- **No deployment circuit breaker, autoscaling alarm, minimum healthy percent,
  or SQS backlog scaling is present**.

## Existing test coverage gap

The existing tests pass because they cover only retry timing, a small compliance
predicate, and in-process slot acquisition/release:

- [test_retry.py](../tests/test_retry.py) checks backoff arithmetic.
- [test_compliance.py](../tests/test_compliance.py) checks broad hour values and
  attempt caps, but not exact dial-time boundaries or 19:xx.
- [test_slots.py](../tests/test_slots.py) checks acquire/release under one
  process.

There is no dispatcher test, no scheduler multi-replica test, no vendor 429/CDR
reconciliation test, no hanging-call test, no PTP revalidation test, no
SIGTERM/drain test, and no health/log/infra test. Passing tests therefore do not
demonstrate that the campaign is safe.