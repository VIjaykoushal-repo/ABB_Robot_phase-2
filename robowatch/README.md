# ROBOWATCH — Phase 2

Self-hosted, on-premise **robot fleet monitoring** for ABB IRC5 (RobotWare 6.x)
robots. A lightweight, no-license-cost alternative to ABB OptiFact: it collects
status, events, motion data and program backups from robots over **Robot Web
Services (RWS)**, stores them locally, and presents them in a web dashboard
organised as **Area → Cell → Robot**.

Everything runs on one always-on PC. **No cloud.**

> Built for the VinFast Body Shop · Haiphong controls team. Validated transport
> assumptions: ABB IRC5, RobotWare **6.10.0069**, RWS over the WAN port with
> HTTP Digest auth, 616-1 PC Interface + 614-1 FTP/SFTP present.

---

## Architecture

Three long-running services on one PC plus the UI (see the spec for the full
diagram):

| Service     | Role |
|-------------|------|
| **collector** (Python) | Runs 24/7. One reused RWS Digest session per robot; polls status/mode/ctrlstate/cycle, reads the event log, samples Tier-2 torque/ratios, runs scheduled/manual backups (RWS trigger → SFTP fetch → retention). Writes time-series to InfluxDB and the latest status snapshot to SQLite. |
| **InfluxDB 2.x** | Time-series store (trends, torque history, optional Grafana). |
| **SQLite**  | Relational config: the area/cell/robot tree, backup index, live-status snapshot. |
| **webapp** (FastAPI) | Serves the dashboard + the `/api/...` the UI calls; hosts the Configurator. Read-mostly. |

The collector and the web app share the `collector/` package
(`config_store`, `credentials`, `backup`, `rws_client`) and communicate
**indirectly through SQLite** — so the collector keeps logging even if nobody
has the dashboard open.

---

## Quick start (Docker)

```bash
cd robowatch
cp .env.example .env
# IMPORTANT: set a real ROBOWATCH_SECRET_KEY and INFLUXDB_TOKEN in .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

docker compose up --build
```

Open **http://localhost:8080**.

By default `.env` ships with `ROBOWATCH_SIMULATE=true`, so the whole stack is
fully demonstrable **without any robot hardware** — the collector emits
realistic synthetic data (including one faulted and one offline robot, and
working backups). Set `ROBOWATCH_SIMULATE=false` to talk to real controllers.

Optional Grafana (ad-hoc trends; the custom UI is the deliverable):

```bash
docker compose --profile grafana up --build   # Grafana on :3000
```

---

## Run from source (no Docker)

```bash
cd robowatch
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r collector/requirements.txt -r webapp/requirements.txt

export ROBOWATCH_SIMULATE=true
export ROBOWATCH_DB=$PWD/robowatch.db
export ROBOWATCH_BACKUP_ROOT=$PWD/backups
# InfluxDB optional when running from source; writes degrade to no-ops if absent.

# terminal 1 — collector (24/7 poller)
cd collector && python main.py

# terminal 2 — web app
cd webapp && uvicorn api:app --host 0.0.0.0 --port 8080
```

See **BUILD.md** for Windows packaging notes.

---

## Using it

**Viewer** — Areas screen rolls up status (worst of `fault > offline > manual >
auto`); drill **Area → Cell → Robot** via cards or breadcrumb. A faulted robot
shows a **blinking red** labelled chip. The robot detail shows live status,
mode, ctrlstate, firmware, axis torque, utilization ratios, the Program Backup
card (with **Back up now**) and a collapsible event log — all from live API data,
refreshed every 5 s.

**Configurator** — add a robot (tag, area, cell, model, IP, user, password,
poll interval, data-point toggles, backup schedule/path). **Test connection**
verifies `/rw/system`. Passwords go to the OS keyring (or an encrypted Fernet
file inside containers) — **never stored in plaintext / never in SQLite**. Adding
a 2nd/3rd robot needs no code change.

---

## API (FastAPI)

| Method | Path | Purpose |
|--------|------|---------|
| GET  | `/api/tree` | areas → cells → robots with rolled-up states |
| GET  | `/api/robot/{tag}` | full live status object (§3.2) |
| GET  | `/api/robot/{tag}/events?page=&size=` | paged event log |
| POST | `/api/robot/{tag}/backup` | trigger manual backup (returns job status) |
| CRUD | `/api/areas`, `/api/cells`, `/api/robots` | configurator |
| POST | `/api/robots/test` | one-shot `/rw/system` connection test |
| GET  | `/api/health` | credential backend + simulate flag |

---

## Data points (enable per robot)

- **Tier 1** (RWS, built first): `status`, `events`, `cycle_time`, `backup`.
- **Tier 1 optional**: `io_signals`, `position`, `sis_counters`.
- **Tier 2** (high-effort, validate on hardware first): `axis_torque` + `ratios`
  (utilization, joint usage, loaded-motion, speed>80%, torque>60%). These need
  per-axis rated max (model-specific, in `collectors/ratios.py: RATED_MAX_NM`)
  and are RobotWare-version sensitive — **prototype on one real RW6.10 robot
  before trusting the numbers.**
- **Not in scope / never shown**: cable wear, weld current / wire / tip-dress
  (separate weld-controller data; not sourced from the robot).

---

## Version sensitivity

RW6 endpoint spellings (e.g. `ctrlstate`) differ from RW7/OmniCore
(`ctrl-state`). They are isolated in `rws_client.py: ENDPOINTS` — a future
controller family is a config change, not a code change. The backup trigger
endpoint is version-specific; **confirm with `curl` against a real controller**
and adjust `ENDPOINTS["rw6"]["backup"]` before relying on it.

## Safety

Read-only for all telemetry. The **only** state-changing call is the explicit,
user/schedule-initiated **backup trigger** (which does not affect robot motion).
Any connection error/timeout marks the robot `offline` and returns a clean
status object — the service never crashes, and recovers when the robot is
reachable again.
