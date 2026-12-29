from __future__ import annotations

import csv
import datetime as dt
import logging
from pathlib import Path
from typing import Any

import httpx

from app.config import (
    ATTR_JUMP_FUEL_AMOUNT,
    ATTR_JUMP_FUEL_TYPE,
    ATTR_JUMP_RANGE,
    CAPITAL_GROUP_IDS,
    CARRIER_GROUP_ID,
    DREAD_GROUP_ID,
    EXCLUDED_REGIONS,
    EXCLUDED_SYSTEMS,
    FAX_GROUP_ID,
    FUZZWORK_CSV_BASE,
    JF_GROUP_ID,
    LANCER_GROUP_ID,
    RACE_TO_FACTION,
    SDE_DIR,
    USER_AGENT,
)
from app.db import get_conn, set_meta

logger = logging.getLogger(__name__)

SDE_FILES = [
    "mapRegions.csv",
    "mapSolarSystems.csv",
    "staStations.csv",
    "invGroups.csv",
    "invTypes.csv",
    "dgmTypeAttributes.csv",
]

# Known Pirate capitals for clean UI categorization
PIRATE_DREAD_NAMES = {
    "Zirnitra",
    "Chemosh",
    "Caiman",
    "Vehement",
    "Sarathiel",
}
PIRATE_FAX_NAMES = {
    "Dagon",
    "Loggerhead",
}


def format_eve_security(true_sec: float) -> float:
    """Format EVE security status to 1 decimal matching in-game rules.

    Rule: if 0.0 < true_sec < 0.05, EVE rounds UP to 0.1.
    Otherwise standard round to 1 decimal (normalizing -0.0 to 0.0).
    """
    if 0.0 < true_sec < 0.05:
        return 0.1
    val = round(true_sec, 1)
    return 0.0 if val == 0.0 else val


def is_cyno_eligible(region_id: int, system_id: int, true_sec: float) -> bool:
    if not (10000001 <= region_id < 11000000):
        return False
    if region_id in EXCLUDED_REGIONS or system_id in EXCLUDED_SYSTEMS:
        return False
    return true_sec < 0.45


def classify_ship_class(group_id: int) -> str:
    if group_id in (DREAD_GROUP_ID, LANCER_GROUP_ID):
        return "Dread"
    if group_id == CARRIER_GROUP_ID:
        return "Carrier"
    if group_id == FAX_GROUP_ID:
        return "FAX"
    if group_id == JF_GROUP_ID:
        return "JF"
    return "Dread"


def classify_dread_hull(name: str, group_id: int) -> str:
    if group_id == LANCER_GROUP_ID:
        return "Lancer"
    if group_id == CARRIER_GROUP_ID:
        return "Carrier"
    if group_id == JF_GROUP_ID:
        return "JF"
    if group_id == FAX_GROUP_ID:
        return "Pirate" if name in PIRATE_FAX_NAMES else "T1"
    lower = name.lower()
    if "navy issue" in lower or "fleet issue" in lower:
        return "Navy"
    if name in PIRATE_DREAD_NAMES:
        return "Pirate"
    return "T1"


def _to_float(val: str | None, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _to_int(val: str | None, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except ValueError:
        return default


def download_sde_csvs(force: bool = False) -> list[Path]:
    SDE_DIR.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    with httpx.Client(timeout=120.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        for fname in SDE_FILES:
            dest = SDE_DIR / fname
            if dest.exists() and not force and dest.stat().st_size > 0:
                paths.append(dest)
                continue
            url = f"{FUZZWORK_CSV_BASE}/{fname}"
            logger.info("Downloading SDE file: %s", url)
            tmp = dest.with_suffix(".csv.tmp")
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=131072):
                        fh.write(chunk)
            tmp.replace(dest)
            paths.append(dest)
    return paths


def sde_is_loaded() -> bool:
    with get_conn() as conn:
        sys_cnt = conn.execute("SELECT COUNT(*) AS c FROM systems").fetchone()["c"]
        dread_cnt = conn.execute("SELECT COUNT(*) AS c FROM dread_hulls").fetchone()["c"]
        return sys_cnt > 1000 and dread_cnt > 0


def ensure_inv_type_volumes() -> int:
    """Populate inv_types.volume from cached invTypes.csv if not yet populated."""
    with get_conn() as conn:
        row = conn.execute("SELECT MAX(volume) AS max_vol FROM inv_types").fetchone()
        if row and (row["max_vol"] or 0.0) > 0:
            return 0
    inv_csv = SDE_DIR / "invTypes.csv"
    if not inv_csv.exists():
        return 0
    updates: list[tuple[float, int]] = []
    with open(inv_csv, "r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            tid = _to_int(r.get("typeID"))
            if not tid:
                continue
            vol = _to_float(r.get("volume"))
            if vol > 0:
                updates.append((vol, tid))
    if updates:
        with get_conn() as conn:
            conn.executemany("UPDATE inv_types SET volume = ? WHERE type_id = ?", updates)
        logger.info("Migrated inv_types.volume for %d items from cached SDE CSV", len(updates))
    return len(updates)


def ensure_dread_factions() -> int:
    """Populate dread_hulls.faction from cached invTypes.csv if any row is blank."""
    with get_conn() as conn:
        missing = conn.execute("SELECT type_id FROM dread_hulls WHERE faction = '' OR faction IS NULL").fetchall()
        if not missing:
            return 0
        missing_ids = {int(r["type_id"]) for r in missing}
    inv_csv = SDE_DIR / "invTypes.csv"
    if not inv_csv.exists():
        return 0
    updates: list[tuple[str, int]] = []
    with open(inv_csv, "r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            tid = _to_int(r.get("typeID"))
            if tid not in missing_ids:
                continue
            race_id = _to_int(r.get("raceID"))
            faction = RACE_TO_FACTION.get(race_id, "Other")
            updates.append((faction, tid))
    if updates:
        with get_conn() as conn:
            conn.executemany("UPDATE dread_hulls SET faction = ? WHERE type_id = ?", updates)
        logger.info("Migrated dread_hulls.faction for %d dread hulls from cached SDE CSV", len(updates))
    return len(updates)


def ensure_capitals_and_groups() -> bool:
    """Ensure inv_groups and all sub-super capital classes (Dread, Carrier, FAX, JF) are loaded."""
    with get_conn() as conn:
        grp_cnt = conn.execute("SELECT COUNT(*) AS c FROM inv_groups").fetchone()["c"]
        cls_cnt = conn.execute("SELECT COUNT(DISTINCT ship_class) AS c FROM dread_hulls").fetchone()["c"]
    if grp_cnt > 100 and cls_cnt >= 4:
        return False
    logger.info("Upgrading SDE import for inv_groups and all capital classes (Dread/Carrier/FAX/JF)...")
    import_sde(force_download=False)
    return True


def import_sde(force_download: bool = False) -> dict[str, Any]:
    download_sde_csvs(force=force_download)

    # 1. Regions
    regions: list[tuple[int, str]] = []
    with open(SDE_DIR / "mapRegions.csv", "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            rid = _to_int(row.get("regionID"))
            rname = (row.get("regionName") or "").strip()
            if rid and rname:
                regions.append((rid, rname))

    # 2. Stations
    stations: list[tuple[int, int, int, str]] = []
    systems_with_stations: set[int] = set()
    with open(SDE_DIR / "staStations.csv", "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            stid = _to_int(row.get("stationID"))
            sysid = _to_int(row.get("solarSystemID"))
            rid = _to_int(row.get("regionID"))
            sname = (row.get("stationName") or "").strip()
            if stid and sysid:
                stations.append((stid, sysid, rid, sname))
                systems_with_stations.add(sysid)

    # 3. Solar systems
    systems: list[tuple[Any, ...]] = []
    with open(SDE_DIR / "mapSolarSystems.csv", "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            sysid = _to_int(row.get("solarSystemID"))
            rid = _to_int(row.get("regionID"))
            cid = _to_int(row.get("constellationID"))
            name = (row.get("solarSystemName") or "").strip()
            if not sysid or not name:
                continue
            x = _to_float(row.get("x"))
            y = _to_float(row.get("y"))
            z = _to_float(row.get("z"))
            true_sec = _to_float(row.get("security"))
            sec_disp = format_eve_security(true_sec)
            kspace = 1 if (10000001 <= rid < 11000000 and rid not in EXCLUDED_REGIONS and sysid not in EXCLUDED_SYSTEMS) else 0
            cyno_ok = 1 if is_cyno_eligible(rid, sysid, true_sec) else 0
            has_sta = 1 if sysid in systems_with_stations else 0
            systems.append((sysid, rid, cid, name, x, y, z, true_sec, sec_disp, kspace, cyno_ok, has_sta))

    # 3b. invGroups (for categoryID == 7 Modules check)
    inv_groups: list[tuple[int, int, str]] = []
    with open(SDE_DIR / "invGroups.csv", "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            gid = _to_int(row.get("groupID"))
            catid = _to_int(row.get("categoryID"))
            gname = (row.get("groupName") or "").strip()
            if gid:
                inv_groups.append((gid, catid, gname))

    # 4. invTypes + identify all sub-super capitals (Dread, Lancer, Carrier, FAX, JF)
    inv_types: list[tuple[int, int, str, int, float]] = []
    type_names: dict[int, str] = {}
    dread_candidates: dict[int, tuple[str, int, str]] = {}
    with open(SDE_DIR / "invTypes.csv", "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            tid = _to_int(row.get("typeID"))
            gid = _to_int(row.get("groupID"))
            name = (row.get("typeName") or "").strip()
            published = _to_int(row.get("published"))
            volume = _to_float(row.get("volume"))
            race_id = _to_int(row.get("raceID"))
            if not tid:
                continue
            inv_types.append((tid, gid, name, published, volume))
            type_names[tid] = name
            if published == 1 and gid in CAPITAL_GROUP_IDS and name:
                faction = RACE_TO_FACTION.get(race_id, "Other")
                dread_candidates[tid] = (name, gid, faction)

    # 5. Dogma attributes for capital jump range / fuel
    dread_attrs: dict[int, dict[int, float]] = {tid: {} for tid in dread_candidates}
    with open(SDE_DIR / "dgmTypeAttributes.csv", "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            tid = _to_int(row.get("typeID"))
            if tid not in dread_attrs:
                continue
            aid = _to_int(row.get("attributeID"))
            if aid in (ATTR_JUMP_FUEL_TYPE, ATTR_JUMP_RANGE, ATTR_JUMP_FUEL_AMOUNT):
                vi = row.get("valueInt")
                vf = row.get("valueFloat")
                val = _to_float(vf) if (vf is not None and vf != "") else _to_float(vi)
                dread_attrs[tid][aid] = val

    dread_hulls: list[tuple[Any, ...]] = []
    for tid, (name, gid, faction) in sorted(dread_candidates.items(), key=lambda kv: kv[1][0]):
        attrs = dread_attrs.get(tid, {})
        default_range = 5.0 if gid == JF_GROUP_ID else (4.0 if gid == LANCER_GROUP_ID else 3.5)
        base_range = attrs.get(ATTR_JUMP_RANGE, default_range) or default_range
        base_fuel = attrs.get(ATTR_JUMP_FUEL_AMOUNT, 3000.0) or 3000.0
        iso_tid = int(attrs.get(ATTR_JUMP_FUEL_TYPE, 0)) or 17888  # fallback Nitrogen
        iso_name = type_names.get(iso_tid, f"Isotopes ({iso_tid})")
        ship_class = classify_ship_class(gid)
        category = classify_dread_hull(name, gid)
        dread_hulls.append((tid, name, gid, ship_class, category, faction, base_range, base_fuel, iso_tid, iso_name))

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute("DELETE FROM regions")
        conn.executemany("INSERT INTO regions (region_id, region_name) VALUES (?, ?)", regions)

        conn.execute("DELETE FROM stations")
        conn.executemany("INSERT INTO stations (station_id, system_id, region_id, name) VALUES (?, ?, ?, ?)", stations)

        conn.execute("DELETE FROM systems")
        conn.executemany(
            """
            INSERT INTO systems (
                system_id, region_id, constellation_id, name, x, y, z,
                true_sec, sec_display, is_kspace, is_cyno_eligible, has_npc_station
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            systems,
        )

        conn.execute("DELETE FROM inv_groups")
        conn.executemany("INSERT INTO inv_groups (group_id, category_id, group_name) VALUES (?, ?, ?)", inv_groups)

        conn.execute("DELETE FROM inv_types")
        conn.executemany("INSERT INTO inv_types (type_id, group_id, name, published, volume) VALUES (?, ?, ?, ?, ?)", inv_types)

        conn.execute("DELETE FROM dread_hulls")
        conn.executemany(
            """
            INSERT INTO dread_hulls (
                type_id, name, group_id, ship_class, category, faction,
                base_range_ly, base_fuel_per_ly, isotope_type_id, isotope_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            dread_hulls,
        )

    set_meta("sde_updated_at", now_iso)
    for fname in SDE_FILES:
        (SDE_DIR / fname).unlink(missing_ok=True)
    try:
        SDE_DIR.rmdir()
    except OSError:
        pass
    logger.info(
        "SDE imported (temp CSVs cleaned): %d regions, %d systems, %d stations, %d types, %d dread hulls",
        len(regions),
        len(systems),
        len(stations),
        len(inv_types),
        len(dread_hulls),
    )
    return {
        "regions": len(regions),
        "systems": len(systems),
        "stations": len(stations),
        "types": len(inv_types),
        "dread_hulls": len(dread_hulls),
        "sde_updated_at": now_iso,
    }
