# VOIZ Campaign Pacer

VOIZ Campaign Pacer is a Python assessment project for an outbound collections
calling service. It schedules eligible borrowers, limits call starts, and
dispatches calls to a telephony provider. The repository includes a local
campaign simulator and an incident investigation for **INC-2411**.

> **Scope:** The simulator uses synthetic borrowers, an in-memory SQLite
> database, an in-memory queue, and a mock telephony vendor. The service
> entrypoint is a local lifecycle demo, not a production connection to AWS,
> RDS, SQS, or a real vendor. Do not deploy this project or use real borrower
> data or credentials.

## Requirements

- Python 3.11 or newer
- `pip`
- Git
- Optional: Docker, for building and running the local service container

The service code uses the Python standard library. `requirements.txt` installs
pytest for the test suite and `tzdata` on Windows for timezone support.

## Setup

### Windows PowerShell

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell prevents activation, you can invoke the environment's Python
directly with `.\.venv\Scripts\python.exe`.

### macOS or Linux

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Run the campaign simulator

Run the default scenario:

```bash
python -m sim.run_campaign
```

The simulator starts at 07:55 IST and runs through 20:00 IST. It prints a
campaign report with call counts, vendor 429 responses, borrower status,
compliance metrics, and queue depth.

Save a machine-readable report:

```powershell
New-Item -ItemType Directory -Force out | Out-Null
python -m sim.run_campaign --seed 2 --json out\seed2.json
```

On macOS or Linux:

```bash
mkdir -p out
python -m sim.run_campaign --seed 2 --json out/seed2.json
```

The JSON output path's parent directory must already exist. For available
options, run:

```bash
python -m sim.run_campaign --help
```

| Option | Default | Description |
|---|---:|---|
| `--borrowers` | `8000` | Number of synthetic borrowers |
| `--concurrency` | `40` | Available simulated call slots |
| `--workers` | Same as concurrency | Dispatcher workers |
| `--replicas` | `2` | Scheduler replicas in the simulation |
| `--hang-rate` | `0.02` | Fraction of calls that hang in the mock |
| `--seed` | `7` | Random seed for generated data and mock outcomes |
| `--speed` | `1200` | Simulated seconds per real second |
| `--log` | `logs/pacer.log` | Log file path |
| `--json` | None | Optional path for the JSON report |

Example scenarios:

```bash
python -m sim.run_campaign --seed 2
python -m sim.run_campaign --concurrency 120
python -m sim.run_campaign --replicas 3 --hang-rate 0.05
```

The simulator uses a real-time clock, so wall-clock scheduling can affect
results. Keep the machine and options consistent when comparing reports; use
multiple seeds and scenarios before drawing conclusions. The report's vendor
CDR metrics are the source for placed calls.

## Run tests

```bash
python -m pytest -q
```

## Run the service lifecycle demo

```bash
python -m pacer.main
```

This starts the local service with an empty in-memory store and the mock
telephony provider. It does not load the simulator's generated borrowers.
The health endpoint is `http://localhost:8080/health`.

The service accepts these environment variables:

| Variable | Default | Description |
|---|---:|---|
| `MAX_CONCURRENCY` | `40` | Local dispatcher slot capacity |
| `SHUTDOWN_TIMEOUT_S` | `660` | Graceful shutdown drain limit |
| `HEALTH_PORT` | `8080` | Health endpoint port |
| `LOG_PATH` | `logs/pacer.log` | Log file path |
| `RUN_SCHEDULER` | `true` | Whether to start the scheduler |

Build and run the local container if Docker is available:

```bash
docker build -t voiz-pacer .
docker run --rm -p 8080:8080 voiz-pacer
```

## Architecture and repository map

The intended production flow is borrowers database → scheduler → durable
queue → dispatcher workers → telephony vendor. Production context in this
assessment describes SQS, RDS PostgreSQL, and ECS Fargate; the local simulator
uses in-memory equivalents instead.

| Path | Description |
|---|---|
| `pacer/` | Scheduler, dispatcher, compliance rules, store, and service entrypoint |
| `pacer/telephony.py` | Mock vendor and its call-detail-record ledger |
| `sim/run_campaign.py` | Campaign simulator and scenario options |
| `sim/report.py` | Report generation from simulated database state and vendor CDRs |
| `tests/` | Unit and integration tests |
| `infra/` | Terraform infrastructure for static review |
| `docs/` | Diagnosis, decisions, assumptions, results, and walkthrough material |
| `INCIDENT.md` | Incident report and original symptoms |
| `TASK.md` | Assessment brief and deliverables |
| `REPORT.md` | Incident assessment report |

## Safety and change boundaries

- All included borrower and call data is synthetic. Never add real personal
  data, credentials, or API keys.
- Do not edit `pacer/telephony.py` or `sim/report.py`; they model the vendor
  and measurement harness.
- Changes to `sim/run_campaign.py` are limited to flags or instrumentation,
  not scenario behavior.
- Infrastructure is for review as code only. No AWS account or deployment is
  needed.
