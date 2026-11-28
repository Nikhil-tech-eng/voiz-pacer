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
