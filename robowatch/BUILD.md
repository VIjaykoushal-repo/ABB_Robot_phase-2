# BUILD.md — packaging / running ROBOWATCH on Windows

The demo PC is Windows 10/11. ROBOWATCH runs there either via Docker Desktop
(recommended) or directly from a Python virtual environment.

## Option A — Docker Desktop (recommended)

1. Install **Docker Desktop** (WSL2 backend) and enable it.
2. From a terminal in `robowatch\`:
   ```powershell
   copy .env.example .env
   # generate secrets and paste into .env:
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   docker compose up --build
   ```
3. Browse to <http://localhost:8080>.

Backups land in the `robowatch-data` Docker volume under `/data/backups`. To
write to a Windows share instead, bind-mount it in `docker-compose.yml`, e.g.:

```yaml
  collector:
    volumes:
      - robowatch-data:/data
      - type: bind
        source: \\edge-01\backups
        target: /data/backups
```

## Option B — from source (no Docker)

1. Install **Python 3.11+**.
2. ```powershell
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r collector\requirements.txt -r webapp\requirements.txt
   ```
3. Set environment (PowerShell):
   ```powershell
   $env:ROBOWATCH_SIMULATE   = "true"          # "false" for real robots
   $env:ROBOWATCH_DB         = "$PWD\robowatch.db"
   $env:ROBOWATCH_BACKUP_ROOT= "$PWD\backups"
   ```
   On Windows the collector/web app store robot passwords in **Windows
   Credential Manager** automatically (via `keyring`). No secret key needed.
4. Run the two services in separate terminals:
   ```powershell
   cd collector ; python main.py
   cd webapp ; uvicorn api:app --host 0.0.0.0 --port 8080
   ```

## Run the collector 24/7 as a Windows service

Use **NSSM** (the Non-Sucking Service Manager) to keep the collector alive
across reboots:

```powershell
nssm install RobowatchCollector "C:\robowatch\.venv\Scripts\python.exe" "C:\robowatch\collector\main.py"
nssm set RobowatchCollector AppDirectory "C:\robowatch\collector"
nssm set RobowatchCollector AppEnvironmentExtra ROBOWATCH_DB=C:\robowatch\robowatch.db ROBOWATCH_SIMULATE=false
nssm start RobowatchCollector
```

Repeat for the web app (`uvicorn api:app ...`) or run it under the same scheme.

## InfluxDB (when running from source)

InfluxDB is optional from source — time-series writes degrade to no-ops if it is
unreachable, and the dashboard reads its live snapshot from SQLite. To enable
trends/Grafana, install **InfluxDB 2.x OSS** for Windows, create an org/bucket
/token, and set `INFLUXDB_URL/ORG/BUCKET/TOKEN`.

## Going to real hardware (checklist)

1. Set `ROBOWATCH_SIMULATE=false`.
2. In the Configurator, set each robot's real IP, user, password; click **Test
   connection** (expects `/rw/system` to return firmware + sysname).
3. Confirm the **backup endpoint** with one `curl` against a real controller and
   adjust `collector/rws_client.py: ENDPOINTS["rw6"]["backup"]` if needed.
4. Validate **Tier-2** signal access and per-axis rated max on one RW6.10 robot;
   set real values in `collector/collectors/ratios.py: RATED_MAX_NM` before
   trusting utilization/torque numbers. Ship Tier 1 first.
