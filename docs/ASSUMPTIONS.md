# Assumptions

## Baseline diagnosis

- "Calls after 19:00" is judged as a breach by call start time. A call starting
  at 18:58 and ending at 19:04 is not assumed to breach solely because it ends
  after 19:00. Confirm this interpretation with Lender A compliance.
- RBI-compliant storage in the target region is not established by the source
  data. The inspection assumes `ap-south-1` as the India region to confirm with
  lender compliance and legal/security.
- Untouched baseline metrics vary with seed and wall-clock timing. Seed and
  scenario JSON files are retained for comparison.