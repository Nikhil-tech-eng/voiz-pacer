# Infrastructure notes

## I1 — RDS exposure

- **Symptom/amplification:** The public RDS endpoint and `0.0.0.0/0` PostgreSQL
  ingress allowed internet reachability and exposed borrower state.
- **Fix:** RDS is not publicly accessible, uses `private_subnet_ids`, and port
  5432 accepts traffic only from the ECS tasks security group.
- **Remaining:** RDS encryption, backups, and Multi-AZ are not yet addressed;
  they are handled in the subsequent hardening items.
