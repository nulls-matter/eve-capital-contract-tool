from __future__ import annotations

import json
import logging
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import DB_PATH

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS: dict[str, Any] = {
    "target_system_id": None,
    "jdc": 5,
    "jfc": 5,
    "jf": 4,
    "prefer_stations": True,
    "avoid_incursions": True,
    "npc_only": True,
    "hide_requested_items": True,
    "selected_dreads": [],  # empty = all capitals
    "ship_filter_classes": [],  # multi-select: Dread, Carrier, FAX, JF
    "ship_filter_categories": [],  # multi-select: T1, Navy, Lancer, Pirate
    "ship_filter_factions": [],  # multi-select: Amarr, Caldari, Gallente, Minmatar, Triglavian
    "collapsed_hull_groups": [],  # e.g. ["Carrier", "JF"]
    "max_jumps": None,
    "max_price_b": None,
    "search": "",
}


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _configure_journal_mode(conn: sqlite3.Connection) -> None:
    mode = os.getenv("SQLITE_JOURNAL_MODE", "WAL").strip().upper()
    if mode not in {"WAL", "DELETE", "TRUNCATE", "PERSIST", "MEMORY", "OFF"}:
        mode = "WAL"
    try:
        conn.execute(f"PRAGMA journal_mode={mode};")
    except sqlite3.OperationalError as exc:
        logger.warning("SQLite journal_mode=%s failed (%s); falling back to DELETE", mode, exc)
        conn.execute("PRAGMA journal_mode=DELETE;")


def init_db() -> None:
    with get_conn() as conn:
        _configure_journal_mode(conn)
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE TABLE IF NOT EXISTS regions (
                region_id INTEGER PRIMARY KEY,
                region_name TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS systems (
                system_id INTEGER PRIMARY KEY,
                region_id INTEGER NOT NULL,
                constellation_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                x REAL NOT NULL,
                y REAL NOT NULL,
                z REAL NOT NULL,
                true_sec REAL NOT NULL,
                sec_display REAL NOT NULL,
                is_kspace INTEGER NOT NULL,
                is_cyno_eligible INTEGER NOT NULL,
                has_npc_station INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_systems_name ON systems(name);
            CREATE INDEX IF NOT EXISTS idx_systems_cyno ON systems(is_cyno_eligible);

            CREATE TABLE IF NOT EXISTS stations (
                station_id INTEGER PRIMARY KEY,
                system_id INTEGER NOT NULL,
                region_id INTEGER NOT NULL,
                name TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS inv_groups (
                group_id INTEGER PRIMARY KEY,
                category_id INTEGER NOT NULL,
                group_name TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS inv_types (
                type_id INTEGER PRIMARY KEY,
                group_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                published INTEGER NOT NULL,
                volume REAL NOT NULL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS dread_hulls (
                type_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                ship_class TEXT NOT NULL DEFAULT 'Dread',
                category TEXT NOT NULL,
                faction TEXT NOT NULL DEFAULT '',
                base_range_ly REAL NOT NULL,
                base_fuel_per_ly REAL NOT NULL,
                isotope_type_id INTEGER NOT NULL,
                isotope_name TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS structures (
                structure_id INTEGER PRIMARY KEY,
                solar_system_id INTEGER,
                region_id INTEGER,
                name TEXT,
                is_public INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS incursions (
                system_id INTEGER PRIMARY KEY
            );

            CREATE TABLE IF NOT EXISTS ignored_systems (
                system_id INTEGER PRIMARY KEY,
                note TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'ignore',
                added_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS system_sov (
                system_id INTEGER PRIMARY KEY,
                alliance_id INTEGER,
                corporation_id INTEGER,
                faction_id INTEGER
            );

            CREATE TABLE IF NOT EXISTS alliances (
                alliance_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                ticker TEXT NOT NULL DEFAULT '',
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS refresh_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                trigger_type TEXT NOT NULL DEFAULT 'refresh',
                status TEXT NOT NULL,
                stage TEXT NOT NULL DEFAULT '',
                http_status INTEGER,
                error_message TEXT,
                contracts_count INTEGER NOT NULL DEFAULT 0,
                total_public_contracts INTEGER NOT NULL DEFAULT 0,
                structures_count INTEGER NOT NULL DEFAULT 0,
                incursions_count INTEGER NOT NULL DEFAULT 0,
                sov_systems_count INTEGER NOT NULL DEFAULT 0,
                janice_priced_count INTEGER NOT NULL DEFAULT 0,
                scrape_end TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_refresh_logs_started ON refresh_logs(started_at DESC);

            CREATE TABLE IF NOT EXISTS janice_prices (
                type_id INTEGER PRIMARY KEY,
                sell_price REAL NOT NULL DEFAULT 0.0,
                buy_price REAL NOT NULL DEFAULT 0.0,
                split_price REAL NOT NULL DEFAULT 0.0,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS contracts (
                contract_id INTEGER PRIMARY KEY,
                type TEXT NOT NULL,
                title TEXT,
                price REAL NOT NULL,
                volume REAL NOT NULL,
                date_issued TEXT,
                date_expired TEXT,
                region_id INTEGER,
                system_id INTEGER,
                start_location_id INTEGER,
                station_id INTEGER,
                station_name TEXT,
                is_npc_station INTEGER NOT NULL DEFAULT 0,
                has_requested_items INTEGER NOT NULL DEFAULT 0,
                has_abyssal INTEGER NOT NULL DEFAULT 0,
                has_bpc INTEGER NOT NULL DEFAULT 0,
                primary_dread_type_id INTEGER,
                dread_count INTEGER NOT NULL DEFAULT 0,
                included_item_count INTEGER NOT NULL DEFAULT 0,
                hull_value REAL NOT NULL DEFAULT 0.0,
                hull_price_source TEXT NOT NULL DEFAULT 'none',
                extras_value REAL NOT NULL DEFAULT 0.0,
                estimated_value REAL NOT NULL DEFAULT 0.0,
                delta_isk REAL,
                delta_pct REAL
            );

            CREATE INDEX IF NOT EXISTS idx_contracts_dread ON contracts(primary_dread_type_id);
            CREATE INDEX IF NOT EXISTS idx_contracts_system ON contracts(system_id);

            CREATE TABLE IF NOT EXISTS contract_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contract_id INTEGER NOT NULL,
                type_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                is_included INTEGER NOT NULL,
                is_blueprint_copy INTEGER NOT NULL DEFAULT 0,
                material_efficiency INTEGER,
                time_efficiency INTEGER,
                runs INTEGER,
                is_dread INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_contract_items_cid ON contract_items(contract_id);
            CREATE INDEX IF NOT EXISTS idx_contract_items_tid ON contract_items(type_id);

            CREATE TABLE IF NOT EXISTS hull_price_stats (
                type_id INTEGER PRIMARY KEY,
                janice_sell_price REAL NOT NULL DEFAULT 0.0,
                avg_hull_price REAL,
                median_hull_price REAL,
                min_hull_price REAL,
                max_hull_price REAL,
                sample_count INTEGER NOT NULL DEFAULT 0,
                outlier_count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS hull_price_samples (
                contract_id INTEGER PRIMARY KEY,
                type_id INTEGER NOT NULL,
                contract_price REAL NOT NULL,
                extras_value REAL NOT NULL,
                implied_hull_price REAL NOT NULL,
                is_outlier INTEGER NOT NULL DEFAULT 0,
                outlier_reason TEXT,
                date_issued TEXT,
                system_id INTEGER,
                station_name TEXT,
                is_npc_station INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_hull_samples_tid ON hull_price_samples(type_id);

            CREATE TABLE IF NOT EXISTS hull_price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_at TEXT NOT NULL,
                type_id INTEGER NOT NULL,
                avg_hull_price REAL,
                median_hull_price REAL,
                min_hull_price REAL,
                max_hull_price REAL,
                sample_count INTEGER NOT NULL DEFAULT 0,
                outlier_count INTEGER NOT NULL DEFAULT 0,
                UNIQUE(snapshot_at, type_id)
            );

            CREATE INDEX IF NOT EXISTS idx_hull_history_tid_ts ON hull_price_history(type_id, snapshot_at);

            CREATE TABLE IF NOT EXISTS contract_price_history (
                contract_id INTEGER PRIMARY KEY,
                type_id INTEGER NOT NULL,
                contract_price REAL NOT NULL,
                extras_value REAL NOT NULL,
                implied_hull_price REAL NOT NULL,
                is_outlier INTEGER NOT NULL DEFAULT 0,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                date_expired TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                resolved_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_cph_tid_last ON contract_price_history(type_id, last_seen_at);
            """
        )
        # Migrate existing DBs: add inv_types.volume if missing
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(inv_types)").fetchall()}
        if "volume" not in cols:
            conn.execute("ALTER TABLE inv_types ADD COLUMN volume REAL NOT NULL DEFAULT 0.0")
        # Migrate existing DBs: add dread_hulls.faction if missing
        dcols = {r["name"] for r in conn.execute("PRAGMA table_info(dread_hulls)").fetchall()}
        if "faction" not in dcols:
            conn.execute("ALTER TABLE dread_hulls ADD COLUMN faction TEXT NOT NULL DEFAULT ''")
        if "ship_class" not in dcols:
            conn.execute("ALTER TABLE dread_hulls ADD COLUMN ship_class TEXT NOT NULL DEFAULT 'Dread'")
        # Migrate existing DBs: add ignored_systems.mode if missing
        icols = {r["name"] for r in conn.execute("PRAGMA table_info(ignored_systems)").fetchall()}
        if "mode" not in icols:
            conn.execute("ALTER TABLE ignored_systems ADD COLUMN mode TEXT NOT NULL DEFAULT 'ignore'")


def get_meta(key: str, default: str | None = None) -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row and row["value"] is not None else default


def set_meta(key: str, value: str | None) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def get_all_meta() -> dict[str, str | None]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM meta").fetchall()
        return {r["key"]: r["value"] for r in rows}


def get_settings() -> dict[str, Any]:
    result = dict(DEFAULT_SETTINGS)
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for r in rows:
            try:
                result[r["key"]] = json.loads(r["value"])
            except Exception:
                result[r["key"]] = r["value"]
    return result


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = get_settings()
    for k, v in updates.items():
        if k in DEFAULT_SETTINGS:
            current[k] = v
    # Clamp skill levels to 1-5
    for sk in ("jdc", "jfc", "jf"):
        try:
            current[sk] = max(1, min(5, int(current[sk])))
        except Exception:
            current[sk] = DEFAULT_SETTINGS[sk]
    with get_conn() as conn:
        for k, v in current.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, json.dumps(v)),
            )
    return current


def insert_refresh_log(
    *,
    started_at: str,
    finished_at: str,
    duration_ms: int,
    trigger_type: str,
    status: str,
    stage: str = "",
    http_status: int | None = None,
    error_message: str | None = None,
    contracts_count: int = 0,
    total_public_contracts: int = 0,
    structures_count: int = 0,
    incursions_count: int = 0,
    sov_systems_count: int = 0,
    janice_priced_count: int = 0,
    scrape_end: str | None = None,
) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO refresh_logs (
                started_at, finished_at, duration_ms, trigger_type, status, stage,
                http_status, error_message, contracts_count, total_public_contracts,
                structures_count, incursions_count, sov_systems_count, janice_priced_count, scrape_end
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                started_at,
                finished_at,
                duration_ms,
                trigger_type,
                status,
                stage,
                http_status,
                error_message,
                contracts_count,
                total_public_contracts,
                structures_count,
                incursions_count,
                sov_systems_count,
                janice_priced_count,
                scrape_end,
            ),
        )
        conn.execute(
            "DELETE FROM refresh_logs WHERE id NOT IN (SELECT id FROM refresh_logs ORDER BY id DESC LIMIT 500)"
        )
        return int(cur.lastrowid or 0)


def get_refresh_logs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM refresh_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(500, int(limit))),),
        ).fetchall()
        return [dict(r) for r in rows]
