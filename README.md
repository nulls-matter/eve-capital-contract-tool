# EVE Capital Contract Tool

*Created by **Zeros Mu** (EVE Online)*

A self-hosted Docker web app for finding EVE Online sub-super capital contracts (Dreadnoughts, Carriers, FAX, and Jump Freighters), calculating DOTLAN-matched cyno jump routes, and estimating contract value deltas against Jita prices.

## Features
- **All sub-super capitals** grouped by class (`Dread`, `Carrier`, `FAX`, `JF`), sub-type (`T1`, `Navy`, `Lancer`, `Pirate`), and faction with composable multi-select filters.
- **DOTLAN-matched cyno jump planner** using exact `9.46e15 m/LY` SDE coordinates, `JDC`/`JFC`/`JF` skills, station-system preference, incursion avoidance, and dual `JFC + JF` fuel math for Jump Freighters.
- **Janice Jita immediate sell pricing** with a **3-day per-item cache** to minimize API calls, plus 30-day rolling historical hull averages and outlier filtering (`0.25×–3.0×` median).
- **Ignore & Warn routing list** (`#/avoid`) — exclude dangerous systems as midpoints or warn/highlight them across routes and tables.
- **Quick copy tools** — one-click copy for EVE in-game contract links, system names, and station names, plus direct links to DOTLAN and Janice appraisals.
- **Conditional EVE Ref pulls & incremental SQLite diffs** — checks `x-bz-info-src_last_modified_millis` via `HEAD` before downloading and ignores empty outage archives (`< 10 KB`). Zero ESI calls.
- **0.00% idle CPU** via an event-driven Uvicorn server (`app/server.py`) with no polling loops or periodic healthcheck probes.

## Quick Start (Docker)

1. **Clone the repository:**
   ```bash
   git clone https://github.com/nulls-matter/eve-capital-contract-tool.git
   cd eve-capital-contract-tool
   ```

2. **Create `.env` (recommended for Janice pricing):**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and add your free API key from [Janice](https://janice.e-351.com/) as `JANICE_API_KEY`.
   *(The container will still start without `.env`, but pricing non-hull extras requires a Janice key.)*

3. **Build and start:**
   ```bash
   docker compose up -d --build
   ```

4. **Open and bootstrap data:**
   Open `http://localhost:8000` and click **Sync** in the top-right corner. The first sync downloads the Fuzzwork SDE, EVE Ref public contracts/structures/incursions/sovereignty dumps, and initial Janice prices (~30–60 seconds). Later syncs only download feeds that have changed and reuse cached Janice prices for 3 days.

## Updating & Managing

```bash
# Pull latest changes and rebuild
git pull
docker compose up -d --build

# View logs
docker compose logs -f

# Stop container
docker compose down
```

Use **Admin → Force Sync** in the web UI whenever you want to bypass unchanged-feed checks and the 3-day Janice cache.

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `JANICE_API_KEY` | *(empty)* | API key for Janice Jita immediate sell pricing and appraisal links. |
| `PORT` | `8000` | Host port mapped to container port `8000`. |
| `BIND_HOST` | `127.0.0.1` | Host interface to bind (`127.0.0.1` = localhost only; set `0.0.0.0` for LAN/reverse proxy). |
| `JANICE_CACHE_TTL_DAYS` | `3` | Days to cache item prices before re-querying Janice. |
| `SQLITE_JOURNAL_MODE` | `WAL` | SQLite journal mode (automatically falls back to `DELETE` if unsupported by a volume mount). |

All state (SDE, cached contracts, price history, settings, Ignore/Warn list, and icons) is persisted in `./data`.

## Running Without Docker

Requires Python 3.13+:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m app.server
```
