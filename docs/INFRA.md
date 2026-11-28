# Infrastructure notes

## I1 — RDS exposure

- **Symptom/amplification:** The public RDS endpoint and `0.0.0.0/0` PostgreSQL
  ingress allowed internet reachability and exposed borrower state.
- **Fix:** RDS is not publicly accessible, uses `private_subnet_ids`, and port
  5432 accepts traffic only from the ECS tasks security group.
- **Remaining:** RDS encryption, backups, and Multi-AZ are not yet addressed;
  they are handled in the subsequent hardening items.

## I2 — Secrets

- **Symptom/amplification:** Plaintext RDS and vendor credentials in Terraform
  and ECS task environment variables are exposed to operators and task metadata.
- **Fix:** RDS uses AWS-managed master credentials; the ECS task consumes the
  generated RDS secret and a dedicated vendor API Secrets Manager secret.
  Placeholder values are not real credentials.
- **Note:** The placeholder vendor secret must be populated outside source
  control during deployment, and the application must compose `DB_URL` with
  `DB_PASSWORD` or consume the DB secret fields directly.

## I3 — Data residency

- **Symptom/amplification:** `us-east-1` placement did not establish that
  lender borrower data remained in India; region-specific records and backups
  could be interpreted as non-compliant.
- **Fix:** The AWS provider, ECS log configuration, and ECR image reference
  are pinned to `ap-south-1`. Private subnets keep ECS and RDS off the public
  internet.
- **Compliance note:** Final data-residence approval remains with lender
  compliance/legal. All replicas, backups, logs, and DR targets must also be
  kept in the approved region and validated before deployment.

## I4 — SQS redelivery and retention

- **Symptom/amplification:** A 60-second visibility timeout was far below the
  600-second dial timeout, so another consumer could receive an in-flight
  borrower and create duplicate calls.
- **Fix:** Visibility timeout is 660 seconds (600-second timeout plus 60-second
  handoff margin), queue retention remains 4 days, and a DLQ retains failed
  work for 14 days after 3 receives.
- **Remaining:** Application leasing must still renew or release the item
  explicitly; the 660-second timeout is a redelivery bound, not a correctness
  mechanism.

## I7 — IAM

- **Symptom/amplification:** A wildcard task policy would allow any AWS API
  access if the container or vendor credentials were compromised.
- **Fix:** ECS task and execution roles are separate. The task role can only
  receive, delete, inspect, and change visibility of the dial queue/DLQ.
  The execution role can pull the named ECR repository, write to the pacer log
  group, and read only the vendor and RDS secrets.
- **Note:** This Terraform assumes the ECR repository is named `voiz-pacer`;
  repository ARNs should be parameterized if the final account layout differs.

## I8 — Logging

- **Symptom/amplification:** Unbounded log retention increased monthly cost,
  and plaintext or PII-bearing application lines could persist in exports.
- **Fix:** CloudWatch logs use a customer-managed, rotating KMS key and a
  30-day retention period.
- **Boundary:** Infrastructure encryption is not PII redaction. PII removal
  is handled in code and remains out of scope for this infra batch.

## I9 — CloudWatch alarms

| Alarm | Metric / threshold | Why it pages early |
|---|---|---|
| Dial queue age | Oldest SQS message >300 seconds for 1 minute | Detects stalled dispatch or a queue backlog within 5 minutes. |
| Dial DLQ | Visible DLQ messages >0 for 1 minute | Detects repeated delivery failures before borrowers are silently stranded. |
| ECS capacity | Running Pacer tasks <2 for 2 minutes | Detects loss of redundancy and scale-in that cuts dialing capacity. |
| RDS CPU | DB CPU >80% for 2 minutes | Detects database contention that delays shared lease and claim operations. |

The optional `alarm_topic_arn` variable supplies the SNS paging target; with no
target, alarms are defined but do not route notifications.

## I10 — Monthly cost estimate

### Method and assumptions

- Prices are planning estimates for AWS `ap-south-1`; taxes, negotiated
  discounts, vendor/SIP charges, NAT gateways, ECR transfer, SQS API retries,
  and RDS I/O/backup growth are excluded.
- ECS uses Fargate at 0.25 vCPU and 0.5 GB per task for 730 hours/month.
- One lender “today” uses 2 tasks continuously, 2,160 starts/day, db.t3.micro
  RDS, 20 GB storage, and 5 GB/month log ingestion.
- 5 lakh dials/day uses 15 million starts/month. The mean 123.2-second occupied
  call estimate from `docs/DIAGNOSIS.md` implies about 713 concurrent calls
  if spread over 24 hours; using 40 channels per task requires at least 18 tasks.
  Vendor cap 30 starts/min implies roughly 347 starts/min at 5 lakh/day and
  at least 12 independent vendor trunks, so the estimate is capacity-driven,
  not a linear extrapolation of the two-task deployment.
- CloudWatch 30-day retention is 5 GB/month today and 100 GB/month at scale.

| Scale | Formula | Estimated monthly AWS compute/data cost |
|---|---|---|
| One lender today | 2 ECS tasks + db.t3.micro RDS + 20 GB storage + SQS/log/KMS/ECR | **$55–$80** |
| 5 lakh dials/day | 18–24 ECS tasks + larger RDS/SQS/logs/KMS/ECR | **$450–$750** |

The scale estimate should be refined after choosing a real call-duration
SLA, database instance size, vendor trunk count, NAT/VPC endpoints, and actual
log volume. It is intentionally not presented as a production quote.

## I5-I6 — ECS and image hardening
- **I5:** Added ECS deployment rollback, 100/200 deployment capacity, an application `/health` check, and fixed two-task capacity with CPU autoscaling removed; addresses ineffective green health, premature scale-in call drops, and scaling beyond the vendor start cap.
- **I6:** Pinned Python 3.11, installed tzdata, and runs as a non-root user while retaining exec-form `CMD`; excludes local/env files from the build context, improving image reproducibility, IST support, and safe signal handling during task shutdowns.
