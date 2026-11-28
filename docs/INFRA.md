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
