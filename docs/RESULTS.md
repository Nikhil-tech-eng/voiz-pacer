# Baseline Results

Untouched baseline, seed 1:

| Metric | Untouched |
|---|---:|
| Dials placed | 2152 |
| Vendor 429s | 52 |
| PTP borrowers | 229 |
| Dials after PTP | 282 |
| Stuck `in_progress` | 40 |
| Duplicate dials within 10 minutes | 106 |
| Borrowers over attempt cap | 252 |
| Attempts burned without dial | 44 |
| Out-of-window dials | 0 |
| Latest dial | 17:45:55 IST |
| Log lines with phone numbers | 4316 |

The saved raw baseline is [out/before.json](../out/before.json).
Additional untouched baselines are in `out/before_seed2.json`,
`out/before_replicas3.json`, `out/before_hang05.json`, and
`out/before_conc120.json`.