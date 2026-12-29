# Changelog

## 2026-12-29 — Security Hardening Pass
- Fixed potential path traversal in `spa_fallback()` (`app/main.py`) by resolving paths and enforcing `is_relative_to(STATIC_DIR_RESOLVED)`.
- Restricted `/api/eve-icon/{type_id}` strictly to `ISOTOPE_TYPE_IDS` to prevent arbitrary disk-fill writes into `data/icons/`.
- Added Pydantic length and list-size bounds on `SettingsUpdate`, `IgnoreSystemPayload`, and `AllianceLabelPayload`.
- Defaulted Docker Compose port binding to `127.0.0.1` (configurable via `BIND_HOST`), dropped all Linux capabilities (`cap_drop: [ALL]`), and added `no-new-privileges:true`.

## 2026-12-29 — Storage, Memory & Performance Optimization Pass
- Compacted `JumpGraph` (`app/jump_planner.py`) from Python tuple lists to stdlib **CSR `array` buffers** (`array('I')` / `array('d')`), slashing idle container RAM while keeping identical routing precision.
- Switched EVE Ref contract archive parsing (`app/sources/everef.py`) to **single-pass bzip2 decompression** and auto-deleted temp archives/dumps after import (`data/sde/`, `public-contracts-latest.v2.tar.bz2`, structures & sov JSONs).
- Removed obsolete `/api/dotlan-favicon` endpoint and unused `DOTLAN_FAVICON_*`, `EVEREF_STRUCTURES_PATH`, and `EVEREF_SOV_PATH` config constants.
- Added `Cache-Control: no-cache` for HTML and `/static/` assets so browsers automatically revalidate updated UI after rebuilds (no manual `Ctrl+F5` needed).
- Trimmed unused `uvicorn[standard]` extras (`watchfiles`, `websockets`, `pyyaml`) from `requirements.txt`, updated `run.ps1` to use `python -m app.server` (0% idle CPU natively too), capped `refresh_logs` at the latest 500 rows, and added `PRAGMA optimize;` after syncs.

## 2026-12-29 — Public Release (eve-capital-contract-tool)
- Standardized naming across the app, Docker image/service/container, and docs to **`eve-capital-contract-tool`**.
- Added `README.md`, turnkey `.env`-optional `docker-compose.yml`, hardened `.gitignore`, and scrubbed local/personal example references for clean public sharing.

## 2026-12-29 — Inline System & Station Copy Buttons Pass
- Added inline **Copy System** icon button to the right of the DOTLAN icon on line 2 of `Origin (Sec)` in Contracts (`Region [dotlan] [copy] · <sov>`) and Hull Detail samples (`Region [dotlan] [copy]`).
- Added inline **Copy Station** icon button left-most on line 2 of the `Station` column in Contracts and Hull Detail samples (`[copy] NPC` / `[copy] Struct`).
- Added grid-aligned **Copy** icon button inside expanded card Jump Route hops (`Role | System | DOTLAN | Copy | Security | Station | Sov/Badges`).
- Added **Copy System** and **Copy Station** buttons (with copy icon and `"Copied!"` feedback) in `.drawer-actions` between `Route` and `Hull Price Breakdown →`.

## 2026-12-22 — Janice 3-Day Cache, Conditional Pulls, Incremental Diffs & Force Sync Pass
- Added **Janice 3-day per-item price cache** (`JANICE_CACHE_TTL_DAYS=3` in `app/config.py`, `app/janice.py`): reuses cached prices `<= 3 days` old, only queries/upserts missing or stale items (never overwriting stale rows on failed batches), and reports `fetched` vs `cached` counts in the Sync banner and Refresh Log.
- Added **conditional EVE Ref `HEAD` version checks** using `x-bz-info-src_last_modified_millis` before downloading Contracts, Structures, Incursions, and Sovereignty dumps; unchanged feeds are skipped completely.
- Added **incremental SQLite diff updates** across `contracts`/`contract_items`, `structures`, `incursions`, and `system_sov` (removed contracts are deleted immediately while `contract_price_history` retains the 30-day lifecycle record).
- Added **Admin Force Sync override** (`Force Sync` button on `#/admin` calling `POST /api/refresh?force=true`, and `?force=true` on `Sync Sov Dump`) to bypass unchanged-feed skips and the 3-day Janice cache on demand.

## 2026-12-22 — Docker Containerization & Zero-Idle-CPU Pass
- Added `.dockerignore` to exclude `.venv/`, `data/`, `.env`, caches, and tests from the image build context.
- Updated `Dockerfile` to bake `CHANGELOG.md` into `/app/CHANGELOG.md`, run a single `uvicorn` worker with no `--reload` watcher and no periodic `HEALTHCHECK` so idle CPU stays at **0.00%**.
- Updated `docker-compose.yml` with image tag `eve-capital-contract-tool:latest` and persistent bind mount `./data:/app/data`.
- Updated `app/db.py` to configure SQLite `journal_mode` once during `init_db()` (via `SQLITE_JOURNAL_MODE`, falling back to `DELETE` on `OperationalError`) and use `PRAGMA busy_timeout=30000;` per connection for reliable Docker bind-mount operation.
- Added `app/server.py` (`ZeroIdleUvicornServer`) replacing Uvicorn's 100ms `main_loop` polling tick with an event-driven `asyncio.Event.wait()` for true **0.00% idle CPU**.

## 2026-12-22 — Outage Guard, Max Cynos Clear & DOTLAN Alignment Pass
- Added **empty/outage EVE Ref archive guard (`< 10 KB`)** in `EveRefContractSource.check_update()`: treats tiny archives as `remote_empty=True` and `update_available=False`, persisted in meta (`last_remote_empty`), and displays an **`EVE Ref outage (empty)`** amber pill instead of prompting `"Update available"` (clicking re-checks rather than triggering a sync).
- Added inline **`✕` clear button** inside the **Max Cynos** input (`#input-max-jumps`, hidden native number spinners); clicking clears `max_jumps` back to `Any`, re-renders immediately, and saves `null` to SQLite.
- Moved **Origin DOTLAN system icon** onto line 2 alongside the Region (and sov tag) in the Contracts `Origin (Sec)` column and Hull Detail samples table.
- Moved **Jumps DOTLAN route icon** onto line 2 alongside `X LY` / `Same sys` in the Contracts `Jumps` column, keeping the jump count `#` centered cleanly on line 1.
- Placed **DOTLAN icon to the right** of labels across all three views: `Region [icon]` (Contracts & Hull Detail samples), `X LY [icon]` / `Same sys [icon]` (Contracts Jumps), and `System [icon]` (expanded card Jump Route hops, grid order `Role | System | DOTLAN | Security | Station | Sov/Badges`).

## 2026-12-22 — Multi-Select Filters & Ignore/Warn Modes Pass
- Added **composable multi-select filters** on both Contracts and Hull Prices: toggle multiple chips across Ship Class, Sub-type, and Faction (`OR` within each dimension, `AND` across dimensions, e.g. `T1 + Navy + Dread`). Filter dimensions persist in SQLite.
- Added **Ignore vs. Warn system modes** on `#/avoid` (`ignored_systems.mode`): **Ignore** excludes systems as cyno midpoints (`IGNORED` red); **Warn** keeps routing through them and highlights them across Contracts, Jump Route hops, Target System meta/autocomplete, and Hull Detail samples (amber `WARN` + note tooltip), with a one-click mode toggle per row.

## 2026-12-22 — Table & Jump Route Polish Pass
- Removed dedicated `Map` column from Contracts table and moved the clickable DOTLAN route icon into the `Jumps` column (now 8 columns).
- Reordered and grid-aligned Jump Route hops as `Role | DOTLAN | System | Security | Station | Sov/Badges` so every column lines up vertically.
- Shortened `"Open DOTLAN Route"` button to **`Route`** (keeping the DOTLAN favicon).
- Changed **Janice** button in expanded card from blue (`btn-primary`) to standard `btn btn-sm`.
- Changed `NPC` station badge from green (`badge-npc`) to neutral muted gray (`badge-cat`).
- Removed `EST` column from Contracts table and merged `Delta` beneath `Contract` price (6 columns total; full EST/Delta/Landed Delta breakdown kept in hover tooltip).
- Replaced DOTLAN favicon with Wanderer's cleaner 48×48 `DOTLAN_ICON` (`static/dotlan-icon.png`).
- Shrunk DOTLAN icons (`11–12px`) to match adjacent text height.
- Removed `Landed Delta` (fuel ISK cost) from Contract tooltip and expanded card metadata row.

## 2026-12-22 — Admin, Logs, Ignore Systems & Sov Pass
- Added **Admin page (`#/admin`)** with system stats, data sync controls, **Refresh & Error Log** (HTTP status codes, stage, duration, error messages, counts), and this **Change Log**.
- Added **Ignore Systems tab (`#/avoid`)** to search, add/remove dangerous solar systems (saved in SQLite with optional note); ignored systems are excluded as cyno midpoints and flagged if origin or target.
- Added **Nullsec sovereignty owners (`Name <tag>`)** via EVE Ref `sovereignty-map-latest.json` (~385 KB) with a local offline alliance name/ticker cache (zero ESI calls; displays `Alliance #<id>` until labeled in Admin).
- Added **Filter bar on Hull Prices (`#/hulls`)** matching Contracts (ship class, sub-type, faction, clear icon, and search).
- Renamed **Refresh & Recalc** button to **Sync** with a sync icon.
- Added **red border highlight** on the snapshot pill when the snapshot is stale or a newer update is available.
- Added **copy icon** on Copy Contract Link, renamed Janice button to **Janice** with cached Janice favicon, and added the **DOTLAN favicon** to Open DOTLAN Route.
- Replaced `S` / `NPC Sta` / `No Sta` station-system text badges with a **DOTLAN-style house icon**.

## 2026-12-22 — All Sub-Super Capitals Pass
- Expanded tracking from dreads to all sub-super capitals: **Dread, Carrier, FAX, and Jump Freighter** (31 hulls).
- Upgraded jump graph to `<= 10.1 LY` and added dual **JFC + JF** fuel reduction for Jump Freighters.
- Added ship class filters and **collapsible** Hull Prices sections (persisted in SQLite).
- Unified `System · Security · DOTLAN` order across Contracts, Jump Route hops, and Hull Detail samples.
- Changed `extras_count` so fuel/ammo/non-module stacks count as `1` item per unique type and only modules count by quantity.
- Moved contract description into the expanded card drawer.
- Switched Hull Prices rows to a single clean line with a larger `24×24` isotope icon.

## 2026-12-22 — Historical Hull Averages, Structures & Formatting Pass
- Added **30-day rolling historical hull averages** (`hull_price_history`, `contract_price_history`), likely-filled detection, `> ±5%` stock-style trend icons, and SVG price history chart on `#/hulls/:typeId`.
- Added **EVE Ref player structure resolution** (`structures-latest.v2.json`) and fixed region joins for private structures.
- Added **resizable table columns** (`localStorage` persisted), **faction filters**, canonical **T1 → Navy → Lancer → Pirate** ordering (A–Z inside each), dynamic JDC jump range on Hull Prices, and **MIN · MEDIAN · MAX · Average** layout.
- Unified global **price** and **LY** formatting across all pages.
- Added **empty-snapshot guard** to prevent wiping cached contracts if EVE Ref returns an empty archive.

## 2026-12-22 — Initial Release
- FastAPI + SQLite + vanilla HTML/CSS/ES-modules SPA (Docker-ready).
- Fuzzwork SDE import, EVE Ref public contracts & incursions dumps, Janice REST v2 Jita pricing, exact `9.46e15 m/LY` DOTLAN-matched cyno jump planner.
