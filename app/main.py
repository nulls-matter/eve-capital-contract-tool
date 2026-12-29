from __future__ import annotations

import datetime as dt
import logging
import threading
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import (
    BASE_DIR,
    CHANGELOG_PATH,
    CLOAK_TYPE_IDS,
    DOTLAN_SYSTEM_BASE,
    EVE_IMAGE_ICON_URL,
    ICONS_DIR,
    ISOTOPE_TYPE_IDS,
    JANICE_API_KEY,
    JANICE_FAVICON_PATH,
    JANICE_FAVICON_URL,
    JF_GROUP_ID,
    MODULE_CATEGORY_ID,
    USER_AGENT,
    WCS_GROUP_ID,
)
from app.db import (
    get_all_meta,
    get_conn,
    get_meta,
    get_refresh_logs,
    get_settings,
    init_db,
    insert_refresh_log,
    save_settings,
    set_meta,
)
from app.incursions import fetch_and_save_incursions, load_incursions
from app.janice import create_janice_appraisal, fetch_janice_prices, load_janice_sell_prices
from app.jump_planner import (
    build_dotlan_url,
    calc_max_jump_range,
    jump_graph,
)
from app.pricing import (
    compute_30d_historical_stats,
    compute_trend,
    recalculate_all_valuations,
)
from app.sde import (
    ensure_capitals_and_groups,
    ensure_dread_factions,
    ensure_inv_type_volumes,
    import_sde,
    sde_is_loaded,
)
from app.sources.everef import EveRefContractSource
from app.sov import fetch_and_save_sov, load_sov_labels, upsert_alliance
from app.structures import fetch_and_save_structures

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

STATIC_DIR = BASE_DIR / "static"
STATIC_DIR_RESOLVED = STATIC_DIR.resolve()
contract_source = EveRefContractSource()

_refresh_lock = threading.Lock()
_refresh_state: dict[str, Any] = {
    "running": False,
    "stage": "idle",
    "error": None,
}


def load_system_flags() -> tuple[set[int], dict[int, str]]:
    """Return (ignored_system_ids, warned_system_notes_map)."""
    ignored_ids: set[int] = set()
    warned_map: dict[int, str] = {}
    with get_conn() as conn:
        rows = conn.execute("SELECT system_id, mode, note FROM ignored_systems").fetchall()
        for r in rows:
            sid = int(r["system_id"])
            mode = (r["mode"] or "ignore").strip().lower()
            if mode == "warn":
                warned_map[sid] = (r["note"] or "").strip()
            else:
                ignored_ids.add(sid)
    return ignored_ids, warned_map


def _set_stage(stage: str, error: str | None = None) -> None:
    _refresh_state["stage"] = stage
    _refresh_state["error"] = error


def _norm_item_tuple(row: tuple[Any, ...]) -> tuple[Any, ...]:
    """Normalize a 10-column contract_items tuple (excluding contract_id) for equality comparison."""
    return (
        int(row[1]),
        str(row[2] or ""),
        int(row[3]),
        int(row[4]),
        int(row[5]),
        int(row[6]) if row[6] is not None else None,
        int(row[7]) if row[7] is not None else None,
        int(row[8]) if row[8] is not None else None,
        int(row[9]),
    )


def _norm_contract_tuple(row: tuple[Any, ...]) -> tuple[Any, ...]:
    """Normalize the 19 raw columns of a contracts row for diff comparison."""
    return (
        int(row[0]),
        str(row[1] or ""),
        str(row[2] or ""),
        float(row[3] or 0.0),
        float(row[4] or 0.0),
        str(row[5] or ""),
        str(row[6] or ""),
        int(row[7]) if row[7] is not None else None,
        int(row[8]) if row[8] is not None else None,
        int(row[9]) if row[9] is not None else None,
        int(row[10]) if row[10] is not None else None,
        str(row[11] or ""),
        int(row[12] or 0),
        int(row[13] or 0),
        int(row[14] or 0),
        int(row[15] or 0),
        int(row[16]) if row[16] is not None else None,
        int(row[17] or 0),
        int(row[18] or 0),
    )


def apply_contracts_diff(
    contract_db_rows: list[tuple[Any, ...]],
    item_db_rows: list[tuple[Any, ...]],
) -> dict[str, int]:
    """Incrementally diff incoming contracts & items against SQLite.

    - Removed contracts are deleted from both `contract_items` and `contracts`.
    - Added contracts and their items are inserted.
    - Modified contracts have their 19 raw columns updated and items replaced.
    - Unchanged contracts are left untouched.
    """
    new_contracts: dict[int, tuple[Any, ...]] = {int(r[0]): _norm_contract_tuple(r) for r in contract_db_rows}
    new_items_raw: dict[int, list[tuple[Any, ...]]] = {}
    new_items_sig: dict[int, list[tuple[Any, ...]]] = {}
    for ir in item_db_rows:
        cid = int(ir[0])
        new_items_raw.setdefault(cid, []).append(ir)
        new_items_sig.setdefault(cid, []).append(_norm_item_tuple(ir))
    for sig_list in new_items_sig.values():
        sig_list.sort(key=lambda t: (t[0], t[2], t[3], t[4], t[5] or -1, t[6] or -1, t[7] or -1))

    with get_conn() as conn:
        existing_c_rows = conn.execute(
            """
            SELECT contract_id, type, title, price, volume,
                   date_issued, date_expired, region_id, system_id,
                   start_location_id, station_id, station_name, is_npc_station,
                   has_requested_items, has_abyssal, has_bpc,
                   primary_dread_type_id, dread_count, included_item_count
            FROM contracts
            """
        ).fetchall()
        existing_contracts: dict[int, tuple[Any, ...]] = {
            int(r["contract_id"]): _norm_contract_tuple(tuple(r)) for r in existing_c_rows
        }

        existing_i_rows = conn.execute(
            """
            SELECT contract_id, type_id, item_name, quantity, is_included,
                   is_blueprint_copy, material_efficiency, time_efficiency, runs, is_dread
            FROM contract_items
            """
        ).fetchall()
        existing_items_sig: dict[int, list[tuple[Any, ...]]] = {}
        for r in existing_i_rows:
            cid = int(r["contract_id"])
            existing_items_sig.setdefault(cid, []).append(_norm_item_tuple(tuple(r)))
        for sig_list in existing_items_sig.values():
            sig_list.sort(key=lambda t: (t[0], t[2], t[3], t[4], t[5] or -1, t[6] or -1, t[7] or -1))

        removed_cids = [cid for cid in existing_contracts if cid not in new_contracts]
        added_cids = [cid for cid in new_contracts if cid not in existing_contracts]
        updated_cids = [
            cid
            for cid, crow in new_contracts.items()
            if cid in existing_contracts
            and (existing_contracts[cid] != crow or existing_items_sig.get(cid, []) != new_items_sig.get(cid, []))
        ]
        unchanged_count = len(new_contracts) - len(added_cids) - len(updated_cids)

        if removed_cids:
            conn.executemany("DELETE FROM contract_items WHERE contract_id = ?", [(cid,) for cid in removed_cids])
            conn.executemany("DELETE FROM contracts WHERE contract_id = ?", [(cid,) for cid in removed_cids])

        if added_cids:
            conn.executemany(
                """
                INSERT INTO contracts (
                    contract_id, type, title, price, volume,
                    date_issued, date_expired, region_id, system_id,
                    start_location_id, station_id, station_name, is_npc_station,
                    has_requested_items, has_abyssal, has_bpc,
                    primary_dread_type_id, dread_count, included_item_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [new_contracts[cid] for cid in added_cids],
            )
            add_items = [ir for cid in added_cids for ir in new_items_raw.get(cid, ())]
            if add_items:
                conn.executemany(
                    """
                    INSERT INTO contract_items (
                        contract_id, type_id, item_name, quantity, is_included,
                        is_blueprint_copy, material_efficiency, time_efficiency, runs, is_dread
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    add_items,
                )

        if updated_cids:
            conn.executemany(
                """
                UPDATE contracts SET
                    type = ?, title = ?, price = ?, volume = ?,
                    date_issued = ?, date_expired = ?, region_id = ?, system_id = ?,
                    start_location_id = ?, station_id = ?, station_name = ?, is_npc_station = ?,
                    has_requested_items = ?, has_abyssal = ?, has_bpc = ?,
                    primary_dread_type_id = ?, dread_count = ?, included_item_count = ?
                WHERE contract_id = ?
                """,
                [(*new_contracts[cid][1:], cid) for cid in updated_cids],
            )
            conn.executemany("DELETE FROM contract_items WHERE contract_id = ?", [(cid,) for cid in updated_cids])
            upd_items = [ir for cid in updated_cids for ir in new_items_raw.get(cid, ())]
            if upd_items:
                conn.executemany(
                    """
                    INSERT INTO contract_items (
                        contract_id, type_id, item_name, quantity, is_included,
                        is_blueprint_copy, material_efficiency, time_efficiency, runs, is_dread
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    upd_items,
                )

    return {
        "added": len(added_cids),
        "updated": len(updated_cids),
        "removed": len(removed_cids),
        "unchanged": unchanged_count,
        "total": len(new_contracts),
    }


def run_full_refresh(force_sde: bool = False, force: bool = False) -> dict[str, Any]:
    if not _refresh_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A refresh is already in progress.")
    _refresh_state["running"] = True
    _set_stage("starting")
    started_dt = dt.datetime.now(dt.timezone.utc)
    started_iso = started_dt.isoformat()
    warnings: list[str] = []
    http_status: int | None = None
    contracts_count = 0
    total_public = 0
    structures_count = 0
    incursions_count = 0
    sov_systems_count = 0
    janice_priced_count = 0
    scrape_end: str | None = None
    log_status = "error"
    log_error: str | None = None

    try:
        # 1. Ensure SDE is present
        if force_sde or not sde_is_loaded():
            _set_stage("downloading_sde")
            import_sde(force_download=force_sde)
            jump_graph.load_from_db()
        elif not jump_graph.is_built():
            _set_stage("building_graph")
            jump_graph.load_from_db()

        # 2. Load capital hulls + station/type lookup maps
        with get_conn() as conn:
            dread_rows = conn.execute("SELECT type_id, name FROM dread_hulls").fetchall()
            dread_ids = {int(r["type_id"]) for r in dread_rows}
            station_rows = conn.execute("SELECT station_id, system_id, name FROM stations").fetchall()
            station_map = {int(r["station_id"]): (int(r["system_id"]), r["name"]) for r in station_rows}
            type_rows = conn.execute("SELECT type_id, name FROM inv_types").fetchall()
            type_name_map = {int(r["type_id"]): r["name"] for r in type_rows}
            existing_contracts_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM contracts").fetchone()["c"])
            existing_hull_stats_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM hull_price_stats").fetchone()["c"])

        # 3. Conditionally fetch player structures dump (HEAD version check unless force=True)
        _set_stage("fetching_structures")
        structure_map, struct_info = fetch_and_save_structures(force=force)
        structures_count = int(struct_info.get("total", len(structure_map)))

        # 4. Conditionally fetch EVE Ref public contracts (HEAD version check unless force=True)
        contracts_skipped = False
        contracts_changed = False
        contract_diff = {"added": 0, "updated": 0, "removed": 0, "unchanged": existing_contracts_cnt, "total": existing_contracts_cnt}
        unique_type_ids: set[int] = set(dread_ids)
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

        if not force:
            local_ver = get_meta("snapshot_remote_version")
            chk = contract_source.check_update(local_ver)
            set_meta("last_update_check_at", now_iso)
            set_meta("last_update_available", "1" if chk.update_available else "0")
            set_meta("last_remote_empty", "1" if chk.remote_empty else "0")
            if chk.remote_version:
                set_meta("last_remote_version", chk.remote_version)
            if chk.remote_empty:
                raise RuntimeError(
                    "EVE Ref latest archive is empty (< 10 KB), likely due to EVE/ESI downtime. "
                    "Keeping existing cached contracts."
                )
            if (not chk.update_available) and existing_contracts_cnt > 0 and chk.error is None:
                contracts_skipped = True
                contracts_count = existing_contracts_cnt
                total_public = int(get_meta("snapshot_total_public") or 0)
                scrape_end = get_meta("snapshot_scrape_end")
                logger.info("Contracts snapshot unchanged (%s); skipping download (%d cached)", local_ver, existing_contracts_cnt)

                # If structures changed while contracts were unchanged, re-resolve non-NPC structure metadata
                if struct_info.get("changed"):
                    with get_conn() as conn:
                        non_npc_rows = conn.execute(
                            "SELECT contract_id, start_location_id, station_id, system_id, station_name FROM contracts WHERE is_npc_station = 0"
                        ).fetchall()
                        struct_updates = []
                        for r in non_npc_rows:
                            loc_id = r["station_id"] or r["start_location_id"]
                            sinfo = structure_map.get(loc_id) if loc_id else None
                            if sinfo is None and r["start_location_id"] and r["start_location_id"] != loc_id:
                                sinfo = structure_map.get(r["start_location_id"])
                            if not sinfo:
                                continue
                            new_sys = sinfo[0] or r["system_id"]
                            new_name = sinfo[1] or r["station_name"]
                            if new_sys != r["system_id"] or new_name != r["station_name"]:
                                struct_updates.append((new_sys, new_name, int(r["contract_id"])))
                        if struct_updates:
                            conn.executemany(
                                "UPDATE contracts SET system_id = ?, station_name = ? WHERE contract_id = ?",
                                struct_updates,
                            )
                            contracts_changed = True
                            contract_diff["updated"] += len(struct_updates)
                            contract_diff["unchanged"] = max(0, contract_diff["unchanged"] - len(struct_updates))

                with get_conn() as conn:
                    trows = conn.execute("SELECT DISTINCT type_id FROM contract_items WHERE is_included = 1").fetchall()
                    for r in trows:
                        unique_type_ids.add(int(r["type_id"]))

        if not contracts_skipped:
            _set_stage("fetching_contracts")
            snapshot = contract_source.fetch_contracts(dread_ids)
            total_public = snapshot.total_public_contracts
            scrape_end = snapshot.scrape_end
            if snapshot.total_public_contracts == 0 or len(snapshot.contracts) == 0:
                raise RuntimeError(
                    f"EVE Ref returned an empty snapshot ({snapshot.total_public_contracts} total contracts, "
                    f"scrape_end={snapshot.scrape_end}). Keeping existing cached contracts."
                )

            contract_db_rows = []
            item_db_rows = []

            for rc in snapshot.contracts:
                loc_id = rc.station_id or rc.start_location_id
                sta_info = station_map.get(loc_id) if loc_id else None
                if sta_info is None and rc.start_location_id and rc.start_location_id != loc_id:
                    sta_info = station_map.get(rc.start_location_id)

                if sta_info is not None:
                    sys_id = sta_info[0]
                    station_id = loc_id if loc_id in station_map else rc.start_location_id
                    station_name = sta_info[1]
                    is_npc_station = 1
                else:
                    struct_rec = structure_map.get(loc_id) if loc_id else None
                    if struct_rec is None and rc.start_location_id and rc.start_location_id != loc_id:
                        struct_rec = structure_map.get(rc.start_location_id)
                    struct_sys_id = struct_rec[0] if struct_rec else None
                    struct_name = struct_rec[1] if struct_rec else None
                    sys_id = struct_sys_id or rc.system_id
                    station_id = loc_id
                    station_name = struct_name or (f"Player Structure ({loc_id})" if loc_id else "Unknown Structure")
                    is_npc_station = 0

                primary_dread_tid: int | None = None
                dread_count = 0
                included_item_count = 0
                has_bpc = 0

                for it in rc.items:
                    is_dread = 1 if (it.is_included and it.type_id in dread_ids) else 0
                    if it.is_included:
                        included_item_count += it.quantity
                        unique_type_ids.add(it.type_id)
                        if it.is_blueprint_copy:
                            has_bpc = 1
                        if is_dread:
                            dread_count += it.quantity
                            if primary_dread_tid is None:
                                primary_dread_tid = it.type_id
                    item_name = type_name_map.get(it.type_id, f"Type {it.type_id}")
                    item_db_rows.append(
                        (
                            rc.contract_id,
                            it.type_id,
                            item_name,
                            it.quantity,
                            1 if it.is_included else 0,
                            1 if it.is_blueprint_copy else 0,
                            it.material_efficiency,
                            it.time_efficiency,
                            it.runs,
                            is_dread,
                        )
                    )

                contract_db_rows.append(
                    (
                        rc.contract_id,
                        rc.type,
                        rc.title,
                        rc.price,
                        rc.volume,
                        rc.date_issued,
                        rc.date_expired,
                        rc.region_id,
                        sys_id,
                        rc.start_location_id,
                        station_id,
                        station_name,
                        is_npc_station,
                        1 if rc.has_requested_items else 0,
                        1 if rc.has_abyssal else 0,
                        has_bpc,
                        primary_dread_tid,
                        dread_count,
                        included_item_count,
                    )
                )

            contract_diff = apply_contracts_diff(contract_db_rows, item_db_rows)
            contracts_count = contract_diff["total"]
            contracts_changed = bool(contract_diff["added"] or contract_diff["updated"] or contract_diff["removed"])
            logger.info(
                "Contracts diff: %d total (+%d added, ~%d updated, -%d removed, %d unchanged)",
                contract_diff["total"],
                contract_diff["added"],
                contract_diff["updated"],
                contract_diff["removed"],
                contract_diff["unchanged"],
            )

            now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
            set_meta("snapshot_scrape_start", snapshot.scrape_start)
            set_meta("snapshot_scrape_end", snapshot.scrape_end)
            set_meta("snapshot_remote_version", snapshot.remote_version)
            set_meta("snapshot_content_length", str(snapshot.content_length) if snapshot.content_length else None)
            set_meta("snapshot_total_public", str(snapshot.total_public_contracts))
            set_meta("snapshot_item_exchange", str(snapshot.item_exchange_contracts))
            set_meta("snapshot_dread_contracts", str(contracts_count))
            set_meta("snapshot_fetched_at", now_iso)
            set_meta("last_update_check_at", now_iso)
            set_meta("last_update_available", "0")
            set_meta("last_remote_empty", "0")
            set_meta("last_remote_version", snapshot.remote_version)

        # 5. Conditionally refresh EVE Ref incursions dump + sov dump (zero ESI calls)
        _set_stage("fetching_incursions")
        incursions, inc_info = fetch_and_save_incursions(force=force)
        incursions_count = len(incursions)

        _set_stage("fetching_sov")
        sov_res = fetch_and_save_sov(force=force)
        sov_systems_count = int(sov_res.get("sov_systems", 0))
        if sov_res.get("warning"):
            warnings.append(str(sov_res["warning"]))
            if sov_res.get("http_status"):
                http_status = int(sov_res["http_status"])

        # 6. Fetch Janice prices (3-day per-item cache unless force=True)
        _set_stage("pricing_janice")
        janice_res = fetch_janice_prices(unique_type_ids, force=force)
        janice_fetched = int(janice_res.get("fetched", 0))
        janice_cached = int(janice_res.get("cached", 0))
        janice_priced_count = janice_fetched

        # 7. Recalculate valuations only when contracts or Janice prices changed (or forced / empty)
        valuations_recalculated = False
        val_stats: dict[str, Any] = {}
        if contracts_changed or janice_fetched > 0 or force or existing_hull_stats_cnt == 0:
            _set_stage("calculating_valuations")
            val_now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
            val_stats = recalculate_all_valuations(snapshot_at=scrape_end or val_now_iso)
            valuations_recalculated = True

        with get_conn() as conn:
            conn.execute("PRAGMA optimize;")

        log_status = "partial" if warnings else "ok"
        log_error = "; ".join(warnings) if warnings else None
        _set_stage("idle")
        return {
            "ok": True,
            "status": log_status,
            "force": force,
            "dread_contracts": contracts_count,
            "total_public_contracts": total_public,
            "contracts_skipped": contracts_skipped,
            "contracts_added": contract_diff["added"],
            "contracts_updated": contract_diff["updated"],
            "contracts_removed": contract_diff["removed"],
            "structures_count": structures_count,
            "structures_skipped": bool(struct_info.get("skipped")),
            "incursion_systems": incursions_count,
            "incursions_skipped": bool(inc_info.get("skipped")),
            "sov_systems": sov_systems_count,
            "sov_skipped": bool(sov_res.get("skipped")),
            "janice_items_priced": janice_fetched,
            "janice_fetched": janice_fetched,
            "janice_cached": janice_cached,
            "valuations_recalculated": valuations_recalculated,
            "valuations": val_stats,
            "scrape_end": scrape_end,
            "warnings": warnings,
        }
    except httpx.HTTPStatusError as exc:
        http_status = exc.response.status_code
        log_error = f"HTTP {http_status}: {exc}"
        logger.exception("Refresh failed (HTTP %s)", http_status)
        _set_stage("error", log_error)
        raise
    except Exception as exc:
        log_error = str(exc)
        logger.exception("Refresh failed")
        _set_stage("error", log_error)
        raise
    finally:
        finished_dt = dt.datetime.now(dt.timezone.utc)
        duration_ms = int((finished_dt - started_dt).total_seconds() * 1000)
        try:
            insert_refresh_log(
                started_at=started_iso,
                finished_at=finished_dt.isoformat(),
                duration_ms=duration_ms,
                trigger_type="force_sync" if force else "sync",
                status=log_status,
                stage=_refresh_state["stage"],
                http_status=http_status,
                error_message=log_error,
                contracts_count=contracts_count,
                total_public_contracts=total_public,
                structures_count=structures_count,
                incursions_count=incursions_count,
                sov_systems_count=sov_systems_count,
                janice_priced_count=janice_priced_count,
                scrape_end=scrape_end,
            )
        except Exception:
            logger.exception("Failed to write refresh log")
        _refresh_state["running"] = False
        _refresh_lock.release()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    if sde_is_loaded():
        ensure_capitals_and_groups()
        ensure_inv_type_volumes()
        ensure_dread_factions()
        jump_graph.load_from_db()
    else:
        logger.info("SDE not yet loaded. Trigger /api/refresh or /api/sde/update to bootstrap.")
    yield


app = FastAPI(title="EVE Capital Contract Tool", lifespan=lifespan)


def _compute_age_seconds(iso_str: str | None) -> int | None:
    if not iso_str:
        return None
    try:
        ts = dt.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        now = dt.datetime.now(dt.timezone.utc)
        return max(0, int((now - ts).total_seconds()))
    except Exception:
        return None


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    meta = get_all_meta()
    incursions = load_incursions()
    ignored, warned = load_system_flags()
    scrape_end = meta.get("snapshot_scrape_end")
    age_s = _compute_age_seconds(scrape_end)
    update_avail = meta.get("last_update_available") == "1"
    with get_conn() as conn:
        sov_cnt = conn.execute("SELECT COUNT(*) AS c FROM system_sov").fetchone()["c"]
        ally_total = conn.execute("SELECT COUNT(DISTINCT alliance_id) AS c FROM system_sov WHERE alliance_id IS NOT NULL").fetchone()["c"]
        ally_cached = conn.execute("SELECT COUNT(*) AS c FROM alliances").fetchone()["c"]
    return {
        "sde_loaded": sde_is_loaded(),
        "graph_ready": jump_graph.is_built(),
        "janice_configured": bool(JANICE_API_KEY),
        "sde_updated_at": meta.get("sde_updated_at"),
        "snapshot_scrape_start": meta.get("snapshot_scrape_start"),
        "snapshot_scrape_end": scrape_end,
        "snapshot_age_seconds": age_s,
        "is_stale": (not scrape_end) or update_avail or (age_s is not None and age_s > 2400),
        "snapshot_fetched_at": meta.get("snapshot_fetched_at"),
        "snapshot_remote_version": meta.get("snapshot_remote_version"),
        "snapshot_total_public": int(meta.get("snapshot_total_public") or 0),
        "snapshot_item_exchange": int(meta.get("snapshot_item_exchange") or 0),
        "snapshot_dread_contracts": int(meta.get("snapshot_dread_contracts") or 0),
        "incursion_systems": len(incursions),
        "incursions_updated_at": meta.get("incursions_updated_at"),
        "ignored_systems_count": len(ignored),
        "warned_systems_count": len(warned),
        "avoid_total_count": len(ignored) + len(warned),
        "sov_systems_count": int(sov_cnt),
        "alliances_cached_count": int(ally_cached),
        "alliances_total_count": int(ally_total),
        "sov_updated_at": meta.get("sov_updated_at"),
        "update_available": update_avail,
        "remote_empty": meta.get("last_remote_empty") == "1",
        "last_update_check_at": meta.get("last_update_check_at"),
        "refresh_state": dict(_refresh_state),
    }


@app.get("/api/check-update")
def api_check_update() -> dict[str, Any]:
    local_ver = get_meta("snapshot_remote_version")
    res = contract_source.check_update(local_ver)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    set_meta("last_update_check_at", now_iso)
    set_meta("last_update_available", "1" if res.update_available else "0")
    set_meta("last_remote_empty", "1" if res.remote_empty else "0")
    if res.remote_version:
        set_meta("last_remote_version", res.remote_version)
    return {
        "update_available": res.update_available,
        "remote_empty": res.remote_empty,
        "remote_version": res.remote_version,
        "local_version": res.local_version,
        "remote_timestamp": res.remote_timestamp,
        "content_length": res.content_length,
        "checked_at": now_iso,
        "error": res.error,
    }


@app.post("/api/refresh")
def api_refresh(force: bool = Query(False)) -> dict[str, Any]:
    try:
        return run_full_refresh(force_sde=False, force=force)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/sde/update")
def api_sde_update() -> dict[str, Any]:
    started_dt = dt.datetime.now(dt.timezone.utc)
    status = "error"
    err_msg: str | None = None
    http_code: int | None = None
    try:
        res = import_sde(force_download=True)
        jump_graph.load_from_db()
        status = "ok"
        return res
    except httpx.HTTPStatusError as exc:
        http_code = exc.response.status_code
        err_msg = f"HTTP {http_code}: {exc}"
        logger.exception("SDE update failed")
        raise HTTPException(status_code=500, detail=err_msg)
    except Exception as exc:
        err_msg = str(exc)
        logger.exception("SDE update failed")
        raise HTTPException(status_code=500, detail=err_msg)
    finally:
        finished_dt = dt.datetime.now(dt.timezone.utc)
        insert_refresh_log(
            started_at=started_dt.isoformat(),
            finished_at=finished_dt.isoformat(),
            duration_ms=int((finished_dt - started_dt).total_seconds() * 1000),
            trigger_type="sde_update",
            status=status,
            stage="sde_update",
            http_status=http_code,
            error_message=err_msg,
        )


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    s = get_settings()
    target_id = s.get("target_system_id")
    target_info = None
    if target_id:
        with get_conn() as conn:
            row = conn.execute(
                """
                SELECT s.system_id, s.name, s.sec_display, s.has_npc_station, r.region_name
                FROM systems s JOIN regions r ON r.region_id = s.region_id
                WHERE s.system_id = ?
                """,
                (int(target_id),),
            ).fetchone()
            if row:
                incursions = load_incursions()
                ignored, warned = load_system_flags()
                sov_labels = load_sov_labels()
                sid = int(row["system_id"])
                sec_d = float(row["sec_display"])
                target_info = {
                    "system_id": sid,
                    "name": row["name"],
                    "sec_display": sec_d,
                    "has_npc_station": bool(row["has_npc_station"]),
                    "region_name": row["region_name"],
                    "incursion": sid in incursions,
                    "ignored": sid in ignored,
                    "warned": sid in warned,
                    "warn_note": warned.get(sid, ""),
                    "sov_owner": sov_labels.get(sid) if sec_d <= 0.0 else None,
                }
    s["target_system"] = target_info
    return s


class SettingsUpdate(BaseModel):
    target_system_id: int | None = None
    jdc: int | None = None
    jfc: int | None = None
    jf: int | None = None
    prefer_stations: bool | None = None
    avoid_incursions: bool | None = None
    npc_only: bool | None = None
    hide_requested_items: bool | None = None
    selected_dreads: list[int] | None = Field(default=None, max_length=100)
    ship_filter_classes: list[str] | None = Field(default=None, max_length=20)
    ship_filter_categories: list[str] | None = Field(default=None, max_length=20)
    ship_filter_factions: list[str] | None = Field(default=None, max_length=20)
    collapsed_hull_groups: list[str] | None = Field(default=None, max_length=20)
    max_jumps: int | None = None
    max_price_b: float | None = None
    search: str | None = Field(default=None, max_length=200)


@app.put("/api/settings")
def api_put_settings(payload: SettingsUpdate) -> dict[str, Any]:
    updates = payload.model_dump(exclude_unset=True)
    save_settings(updates)
    return api_get_settings()


@app.get("/api/systems")
def api_systems(q: str = Query("", min_length=0), limit: int = Query(20, ge=1, le=50)) -> list[dict[str, Any]]:
    term = q.strip()
    incursions = load_incursions()
    ignored, warned = load_system_flags()
    sov_labels = load_sov_labels()
    with get_conn() as conn:
        if term:
            rows = conn.execute(
                """
                SELECT s.system_id, s.name, s.sec_display, s.has_npc_station, r.region_name
                FROM systems s JOIN regions r ON r.region_id = s.region_id
                WHERE s.is_cyno_eligible = 1 AND s.name LIKE ?
                ORDER BY
                    CASE WHEN LOWER(s.name) = LOWER(?) THEN 0
                         WHEN LOWER(s.name) LIKE LOWER(?) THEN 1
                         ELSE 2 END,
                    s.name
                LIMIT ?
                """,
                (f"%{term}%", term, f"{term}%", limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT s.system_id, s.name, s.sec_display, s.has_npc_station, r.region_name
                FROM systems s JOIN regions r ON r.region_id = s.region_id
                WHERE s.is_cyno_eligible = 1
                ORDER BY s.name
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
    out = []
    for r in rows:
        sid = int(r["system_id"])
        sec_d = float(r["sec_display"])
        out.append(
            {
                "system_id": sid,
                "name": r["name"],
                "sec_display": sec_d,
                "has_npc_station": bool(r["has_npc_station"]),
                "region_name": r["region_name"],
                "incursion": sid in incursions,
                "ignored": sid in ignored,
                "warned": sid in warned,
                "warn_note": warned.get(sid, ""),
                "sov_owner": sov_labels.get(sid) if sec_d <= 0.0 else None,
            }
        )
    return out


@app.get("/api/dreads")
def api_dreads() -> list[dict[str, Any]]:
    hist_map = compute_30d_historical_stats()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT d.*,
                   h.janice_sell_price, h.avg_hull_price, h.median_hull_price,
                   h.min_hull_price, h.max_hull_price, h.sample_count, h.outlier_count,
                   (SELECT COUNT(*) FROM contracts c WHERE c.primary_dread_type_id = d.type_id) AS contract_count,
                   (SELECT COUNT(*) FROM contracts c WHERE c.primary_dread_type_id = d.type_id AND c.is_npc_station = 1) AS npc_contract_count
            FROM dread_hulls d
            LEFT JOIN hull_price_stats h ON h.type_id = d.type_id
            ORDER BY
                CASE d.ship_class
                    WHEN 'Dread' THEN 1
                    WHEN 'Carrier' THEN 2
                    WHEN 'FAX' THEN 3
                    WHEN 'JF' THEN 4
                    ELSE 5
                END,
                CASE d.category
                    WHEN 'T1' THEN 1
                    WHEN 'Navy' THEN 2
                    WHEN 'Lancer' THEN 3
                    WHEN 'Pirate' THEN 4
                    ELSE 5
                END,
                d.name ASC
            """
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        tid = int(d["type_id"])
        hs = hist_map.get(tid, {})
        h_avg = hs.get("hist_30d_avg")
        trend_dir, trend_pct = compute_trend(d.get("avg_hull_price"), h_avg)
        d["hist_30d_avg"] = h_avg
        d["hist_30d_count"] = hs.get("hist_30d_count", 0)
        d["hist_30d_filled_avg"] = hs.get("hist_30d_filled_avg")
        d["hist_30d_filled_count"] = hs.get("hist_30d_filled_count", 0)
        d["trend_direction"] = trend_dir
        d["trend_pct"] = trend_pct
        out.append(d)
    return out


@app.get("/api/hulls")
def api_hulls() -> list[dict[str, Any]]:
    return api_dreads()


@app.get("/api/hulls/{type_id}")
def api_hull_detail(type_id: int) -> dict[str, Any]:
    hist_map = compute_30d_historical_stats()
    cutoff_iso = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat()
    with get_conn() as conn:
        hull = conn.execute(
            """
            SELECT d.*,
                   h.janice_sell_price, h.avg_hull_price, h.median_hull_price,
                   h.min_hull_price, h.max_hull_price, h.sample_count, h.outlier_count, h.updated_at
            FROM dread_hulls d
            LEFT JOIN hull_price_stats h ON h.type_id = d.type_id
            WHERE d.type_id = ?
            """,
            (type_id,),
        ).fetchone()
        if not hull:
            raise HTTPException(status_code=404, detail="Dreadnought hull not found.")

        samples = conn.execute(
            """
            SELECT hs.*, s.name AS system_name, s.sec_display, r.region_name, c.title
            FROM hull_price_samples hs
            LEFT JOIN contracts c ON c.contract_id = hs.contract_id
            LEFT JOIN systems s ON s.system_id = hs.system_id
            LEFT JOIN regions r ON r.region_id = COALESCE(s.region_id, c.region_id)
            WHERE hs.type_id = ?
            ORDER BY hs.is_outlier ASC, hs.implied_hull_price ASC
            """,
            (type_id,),
        ).fetchall()

        history_rows = conn.execute(
            """
            SELECT snapshot_at, avg_hull_price, median_hull_price, min_hull_price, max_hull_price, sample_count
            FROM hull_price_history
            WHERE type_id = ? AND snapshot_at >= ?
            ORDER BY snapshot_at ASC
            """,
            (type_id, cutoff_iso),
        ).fetchall()

        sample_cids = [int(r["contract_id"]) for r in samples]
        items_by_cid: dict[int, list[dict[str, Any]]] = {cid: [] for cid in sample_cids}
        if sample_cids:
            janice_sell = load_janice_sell_prices()
            placeholders = ",".join("?" for _ in sample_cids)
            item_rows = conn.execute(
                f"""
                SELECT contract_id, type_id, item_name, quantity, is_included, is_blueprint_copy, is_dread
                FROM contract_items
                WHERE contract_id IN ({placeholders}) AND is_included = 1
                ORDER BY is_dread DESC, item_name ASC
                """,
                tuple(sample_cids),
            ).fetchall()
            for ir in item_rows:
                unit_p = 0.0 if ir["is_blueprint_copy"] else janice_sell.get(int(ir["type_id"]), 0.0)
                qty = int(ir["quantity"])
                items_by_cid[int(ir["contract_id"])].append(
                    {
                        "type_id": int(ir["type_id"]),
                        "item_name": ir["item_name"],
                        "quantity": qty,
                        "is_blueprint_copy": bool(ir["is_blueprint_copy"]),
                        "is_dread": bool(ir["is_dread"]),
                        "unit_sell_price": unit_p,
                        "total_sell_price": unit_p * qty,
                    }
                )

    ignored_ids, warned_map = load_system_flags()
    sample_list = []
    for s in samples:
        d = dict(s)
        sid = int(d["system_id"]) if d.get("system_id") is not None else None
        d["is_outlier"] = bool(d["is_outlier"])
        d["is_npc_station"] = bool(d["is_npc_station"])
        d["ignored"] = bool(sid and sid in ignored_ids)
        d["warned"] = bool(sid and sid in warned_map)
        d["warn_note"] = warned_map.get(sid, "") if sid else ""
        d["items"] = items_by_cid.get(int(s["contract_id"]), [])
        sample_list.append(d)

    hull_dict = dict(hull)
    hs = hist_map.get(type_id, {})
    h_avg = hs.get("hist_30d_avg")
    trend_dir, trend_pct = compute_trend(hull_dict.get("avg_hull_price"), h_avg)
    hull_dict["hist_30d_avg"] = h_avg
    hull_dict["hist_30d_count"] = hs.get("hist_30d_count", 0)
    hull_dict["hist_30d_filled_avg"] = hs.get("hist_30d_filled_avg")
    hull_dict["hist_30d_filled_count"] = hs.get("hist_30d_filled_count", 0)
    hull_dict["trend_direction"] = trend_dir
    hull_dict["trend_pct"] = trend_pct

    return {
        "hull": hull_dict,
        "samples": sample_list,
        "history_series": [dict(hr) for hr in history_rows],
    }


@app.get("/api/contracts")
def api_contracts(
    target_system_id: int | None = None,
    jdc: int | None = None,
    jfc: int | None = None,
    jf: int | None = None,
    prefer_stations: bool | None = None,
    avoid_incursions: bool | None = None,
    npc_only: bool | None = None,
    hide_requested_items: bool | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    target_id = target_system_id if target_system_id is not None else settings.get("target_system_id")
    use_jdc = max(1, min(5, int(jdc if jdc is not None else settings.get("jdc", 5))))
    use_jfc = max(1, min(5, int(jfc if jfc is not None else settings.get("jfc", 5))))
    use_jf = max(1, min(5, int(jf if jf is not None else settings.get("jf", 4))))
    use_pref_sta = bool(prefer_stations if prefer_stations is not None else settings.get("prefer_stations", True))
    use_avoid_inc = bool(avoid_incursions if avoid_incursions is not None else settings.get("avoid_incursions", True))
    use_npc_only = bool(npc_only if npc_only is not None else settings.get("npc_only", True))
    use_hide_req = True if hide_requested_items is None else bool(hide_requested_items)

    incursions = load_incursions()
    ignored_systems, warned_systems = load_system_flags()
    sov_labels = load_sov_labels()
    janice_sell = load_janice_sell_prices()

    with get_conn() as conn:
        dread_rows = conn.execute("SELECT * FROM dread_hulls").fetchall()
        dread_map = {int(r["type_id"]): dict(r) for r in dread_rows}

        where_clauses = ["1=1"]
        params: list[Any] = []
        if use_npc_only:
            where_clauses.append("c.is_npc_station = 1")
        if use_hide_req:
            where_clauses.append("c.has_requested_items = 0")

        contracts = conn.execute(
            f"""
            SELECT c.*,
                   s.name AS system_name, s.sec_display, s.true_sec, s.has_npc_station,
                   r.region_name
            FROM contracts c
            LEFT JOIN systems s ON s.system_id = c.system_id
            LEFT JOIN regions r ON r.region_id = COALESCE(s.region_id, c.region_id)
            WHERE {' AND '.join(where_clauses)}
            ORDER BY c.price ASC
            """,
            tuple(params),
        ).fetchall()

        cids = [int(r["contract_id"]) for r in contracts]
        items_by_cid: dict[int, list[dict[str, Any]]] = {cid: [] for cid in cids}
        if cids:
            placeholders = ",".join("?" for _ in cids)
            item_rows = conn.execute(
                f"""
                SELECT ci.contract_id, ci.type_id, ci.item_name, ci.quantity, ci.is_included,
                       ci.is_blueprint_copy, ci.material_efficiency, ci.time_efficiency, ci.runs, ci.is_dread,
                       COALESCE(t.group_id, 0) AS group_id,
                       COALESCE(g.category_id, 0) AS category_id,
                       COALESCE(t.volume, 0.0) AS volume
                FROM contract_items ci
                LEFT JOIN inv_types t ON t.type_id = ci.type_id
                LEFT JOIN inv_groups g ON g.group_id = t.group_id
                WHERE ci.contract_id IN ({placeholders})
                ORDER BY ci.is_included DESC, ci.is_dread DESC, ci.item_name ASC
                """,
                tuple(cids),
            ).fetchall()
            for ir in item_rows:
                tid = int(ir["type_id"])
                qty = int(ir["quantity"])
                is_bpc = bool(ir["is_blueprint_copy"])
                unit_p = 0.0 if (is_bpc or not ir["is_included"]) else janice_sell.get(tid, 0.0)
                items_by_cid[int(ir["contract_id"])].append(
                    {
                        "type_id": tid,
                        "group_id": int(ir["group_id"]),
                        "category_id": int(ir["category_id"]),
                        "volume": float(ir["volume"]),
                        "item_name": ir["item_name"],
                        "quantity": qty,
                        "is_included": bool(ir["is_included"]),
                        "is_blueprint_copy": is_bpc,
                        "material_efficiency": ir["material_efficiency"],
                        "time_efficiency": ir["time_efficiency"],
                        "runs": ir["runs"],
                        "is_dread": bool(ir["is_dread"]),
                        "unit_sell_price": unit_p,
                        "total_sell_price": unit_p * qty,
                    }
                )

    target_node = jump_graph.systems.get(int(target_id)) if (target_id and jump_graph.is_built()) else None
    target_info = None
    if target_node:
        target_info = {
            "system_id": target_node.system_id,
            "name": target_node.name,
            "region_name": target_node.region_name,
            "sec_display": target_node.sec_display,
            "has_npc_station": target_node.has_npc_station,
            "incursion": target_node.system_id in incursions,
            "ignored": target_node.system_id in ignored_systems,
            "warned": target_node.system_id in warned_systems,
            "warn_note": warned_systems.get(target_node.system_id, ""),
            "sov_owner": sov_labels.get(target_node.system_id) if target_node.sec_display <= 0.0 else None,
        }

    # Run reverse Dijkstra ONCE per distinct base_range_ly (typically just 3.5, 4.0, and 5.0 LY!)
    dijkstra_cache: dict[float, tuple[dict[int, tuple[int, int, float]], dict[int, tuple[int, float]]]] = {}
    if target_node and target_node.is_cyno_eligible:
        distinct_base_ranges = {float(d["base_range_ly"]) for d in dread_map.values()}
        for base_r in distinct_base_ranges:
            max_r = calc_max_jump_range(base_r, use_jdc)
            dijkstra_cache[base_r] = jump_graph.reverse_dijkstra(
                target_system_id=target_node.system_id,
                max_range_ly=max_r,
                prefer_stations=use_pref_sta,
                avoid_incursions=use_avoid_inc,
                incursion_systems=incursions,
                ignored_systems=ignored_systems,
            )

    result_contracts: list[dict[str, Any]] = []
    for c in contracts:
        cid = int(c["contract_id"])
        primary_tid = c["primary_dread_type_id"]
        dread = dread_map.get(int(primary_tid)) if primary_tid else None
        sys_id = int(c["system_id"]) if c["system_id"] is not None else None
        sys_name = c["system_name"] or "Unknown"
        iso_tid = int(dread["isotope_type_id"]) if dread else 0
        iso_name = dread["isotope_name"] if dread else "Isotopes"
        iso_price = janice_sell.get(iso_tid, 0.0) if iso_tid else 0.0
        base_range = float(dread["base_range_ly"]) if dread else 3.5
        base_fuel = float(dread["base_fuel_per_ly"]) if dread else 3000.0

        route = None
        dotlan_url = None
        fuel_units = None
        fuel_isk = None
        landed_delta_isk = None
        if target_node and sys_id and dread:
            dotlan_url = build_dotlan_url(
                ship_name=dread["name"],
                jdc=use_jdc,
                jfc=use_jfc,
                jf=use_jf,
                prefer_stations=use_pref_sta,
                origin_name=sys_name,
                target_name=target_node.name,
            )
            cached = dijkstra_cache.get(base_range)
            if cached:
                route = jump_graph.reconstruct_route(
                    origin_system_id=sys_id,
                    target_system_id=target_node.system_id,
                    cost_map=cached[0],
                    next_hop=cached[1],
                    base_fuel_per_ly=base_fuel,
                    jfc=use_jfc,
                    incursion_systems=incursions,
                    jf=use_jf,
                    is_jf=(int(dread["group_id"]) == JF_GROUP_ID),
                    ignored_systems=ignored_systems,
                    warned_systems=warned_systems,
                    sov_labels=sov_labels,
                )
            if route and route["reachable"]:
                fuel_units = int(route["fuel_units"])
                fuel_isk = fuel_units * iso_price
                if c["delta_isk"] is not None:
                    landed_delta_isk = float(c["delta_isk"]) + fuel_isk

        origin_inc = bool(sys_id and sys_id in incursions)
        origin_ignored = bool(sys_id and sys_id in ignored_systems)
        origin_warned = bool(sys_id and sys_id in warned_systems)
        origin_warn_note = warned_systems.get(sys_id, "") if sys_id else ""
        route_warned = bool(route and route.get("has_warned_hop"))
        route_warned_hops = route.get("warned_hops", []) if route else []
        origin_sec_disp = float(c["sec_display"]) if c["sec_display"] is not None else None
        origin_sov = sov_labels.get(sys_id) if (sys_id and origin_sec_disp is not None and origin_sec_disp <= 0.0) else None
        items = items_by_cid.get(cid, [])
        # Count modules (category_id == 7) by quantity; count fuel/ammo/other non-module stacks as 1 per unique type
        non_module_stack_types: set[int] = set()
        module_count = 0
        for it in items:
            if not it["is_included"] or it["is_dread"]:
                continue
            if it["category_id"] == MODULE_CATEGORY_ID:
                module_count += it["quantity"]
            else:
                non_module_stack_types.add(it["type_id"])
        extras_count = module_count + len(non_module_stack_types)
        extras_volume = round(sum(it["volume"] * it["quantity"] for it in items if it["is_included"] and not it["is_dread"]), 1)
        has_cloak = any(it["is_included"] and it["type_id"] in CLOAK_TYPE_IDS for it in items)
        has_wcs = any(it["is_included"] and it["group_id"] == WCS_GROUP_ID for it in items)
        contract_fuel_units = sum(it["quantity"] for it in items if it["is_included"] and it["type_id"] == iso_tid) if iso_tid else 0
        if fuel_units is None:
            fuel_shortfall: int | None = None
            fuel_insufficient = False
            fuel_status = "unknown"
        elif fuel_units == 0:
            fuel_shortfall = 0
            fuel_insufficient = False
            fuel_status = "ok"
        elif contract_fuel_units == 0:
            fuel_shortfall = fuel_units
            fuel_insufficient = True
            fuel_status = "none"
        elif contract_fuel_units < fuel_units:
            fuel_shortfall = fuel_units - contract_fuel_units
            fuel_insufficient = True
            fuel_status = "low"
        else:
            fuel_shortfall = 0
            fuel_insufficient = False
            fuel_status = "ok"
        dotlan_system_url = f"{DOTLAN_SYSTEM_BASE}/{sys_name.replace(' ', '_')}" if sys_name and sys_name != "Unknown" else None

        result_contracts.append(
            {
                "contract_id": cid,
                "title": c["title"] or "",
                "price": float(c["price"]),
                "volume": float(c["volume"]),
                "extras_volume": extras_volume,
                "has_cloak": has_cloak,
                "has_wcs": has_wcs,
                "date_issued": c["date_issued"],
                "date_expired": c["date_expired"],
                "system_id": sys_id,
                "system_name": sys_name,
                "region_name": c["region_name"] or "Unknown",
                "sec_display": float(c["sec_display"]) if c["sec_display"] is not None else None,
                "station_id": c["station_id"],
                "station_name": c["station_name"] or "Unknown",
                "is_npc_station": bool(c["is_npc_station"]),
                "has_requested_items": bool(c["has_requested_items"]),
                "has_abyssal": bool(c["has_abyssal"]),
                "has_bpc": bool(c["has_bpc"]),
                "origin_incursion": origin_inc,
                "origin_ignored": origin_ignored,
                "origin_warned": origin_warned,
                "origin_warn_note": origin_warn_note,
                "route_warned": route_warned,
                "route_warned_hops": route_warned_hops,
                "sov_owner": origin_sov,
                "primary_dread_type_id": primary_tid,
                "dread_name": dread["name"] if dread else "Unknown Capital",
                "ship_class": dread["ship_class"] if dread else "Dread",
                "dread_category": dread["category"] if dread else "T1",
                "dread_count": int(c["dread_count"]),
                "extras_count": extras_count,
                "hull_value": float(c["hull_value"]),
                "hull_price_source": c["hull_price_source"],
                "extras_value": float(c["extras_value"]),
                "estimated_value": float(c["estimated_value"]),
                "delta_isk": float(c["delta_isk"]) if c["delta_isk"] is not None else None,
                "delta_pct": float(c["delta_pct"]) if c["delta_pct"] is not None else None,
                "isotope_type_id": iso_tid,
                "isotope_name": iso_name,
                "isotope_unit_price": iso_price,
                "max_range_ly": calc_max_jump_range(base_range, use_jdc),
                "jumps": route["jumps"] if route else None,
                "total_ly": route["total_ly"] if route else None,
                "non_station_midpoints": route["non_station_midpoints"] if route else None,
                "fuel_units": fuel_units,
                "contract_fuel_units": contract_fuel_units,
                "fuel_shortfall": fuel_shortfall,
                "fuel_insufficient": fuel_insufficient,
                "fuel_status": fuel_status,
                "fuel_isk": fuel_isk,
                "landed_delta_isk": landed_delta_isk,
                "route": route,
                "dotlan_url": dotlan_url,
                "dotlan_system_url": dotlan_system_url,
                "items": items,
            }
        )

    return {
        "target_system": target_info,
        "skills": {"jdc": use_jdc, "jfc": use_jfc, "jf": use_jf},
        "prefer_stations": use_pref_sta,
        "avoid_incursions": use_avoid_inc,
        "npc_only": use_npc_only,
        "hide_requested_items": use_hide_req,
        "total": len(result_contracts),
        "contracts": result_contracts,
    }


@app.post("/api/contracts/{contract_id}/janice")
def api_contract_janice_link(contract_id: int) -> dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT item_name, quantity
            FROM contract_items
            WHERE contract_id = ? AND is_included = 1 AND is_blueprint_copy = 0
            """,
            (contract_id,),
        ).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="No included items found for this contract.")
    lines = [f"{r['item_name']} {r['quantity']}" for r in rows]
    try:
        return create_janice_appraisal("\n".join(lines))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Janice appraisal failed: {exc}")


@app.get("/api/eve-icon/{type_id}")
def api_eve_icon(type_id: int) -> Response:
    if type_id not in ISOTOPE_TYPE_IDS:
        raise HTTPException(status_code=404, detail="Icon type not supported")
    icon_path = ICONS_DIR / f"{type_id}.png"
    if not icon_path.exists() or icon_path.stat().st_size == 0:
        try:
            url = EVE_IMAGE_ICON_URL.format(type_id=type_id)
            with httpx.Client(timeout=15.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
                r = client.get(url)
                r.raise_for_status()
                icon_path.write_bytes(r.content)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not fetch EVE icon for {type_id}: {exc}")
    return FileResponse(str(icon_path), media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/janice-favicon")
def api_janice_favicon() -> Response:
    if not JANICE_FAVICON_PATH.exists() or JANICE_FAVICON_PATH.stat().st_size == 0:
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
                r = client.get(JANICE_FAVICON_URL)
                r.raise_for_status()
                JANICE_FAVICON_PATH.write_bytes(r.content)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Could not fetch Janice favicon: {exc}")
    return FileResponse(str(JANICE_FAVICON_PATH), media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


# ---------------- Ignore & Warn Systems ----------------
class IgnoreSystemPayload(BaseModel):
    system_id: int
    note: str = Field(default="", max_length=300)
    mode: str = Field(default="ignore", max_length=16)


@app.get("/api/ignored-systems")
def api_list_ignored_systems() -> list[dict[str, Any]]:
    sov_labels = load_sov_labels()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT i.system_id, i.note, i.mode, i.added_at,
                   s.name, s.sec_display, s.has_npc_station, r.region_name
            FROM ignored_systems i
            LEFT JOIN systems s ON s.system_id = i.system_id
            LEFT JOIN regions r ON r.region_id = s.region_id
            ORDER BY i.mode ASC, s.name ASC
            """
        ).fetchall()
    out = []
    for r in rows:
        sid = int(r["system_id"])
        sec_d = float(r["sec_display"]) if r["sec_display"] is not None else None
        out.append(
            {
                "system_id": sid,
                "name": r["name"] or f"System {sid}",
                "sec_display": sec_d,
                "has_npc_station": bool(r["has_npc_station"]),
                "region_name": r["region_name"] or "Unknown",
                "sov_owner": sov_labels.get(sid) if (sec_d is not None and sec_d <= 0.0) else None,
                "note": r["note"] or "",
                "mode": (r["mode"] or "ignore").strip().lower(),
                "added_at": r["added_at"],
            }
        )
    return out


@app.post("/api/ignored-systems")
def api_add_ignored_system(payload: IgnoreSystemPayload) -> dict[str, Any]:
    mode = "warn" if payload.mode.strip().lower() == "warn" else "ignore"
    with get_conn() as conn:
        exists = conn.execute("SELECT system_id FROM systems WHERE system_id = ?", (payload.system_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Solar system not found.")
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO ignored_systems (system_id, note, mode, added_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(system_id) DO UPDATE SET note = excluded.note, mode = excluded.mode
            """,
            (payload.system_id, payload.note.strip(), mode, now_iso),
        )
    return {"ok": True, "system_id": payload.system_id, "mode": mode}


@app.delete("/api/ignored-systems/{system_id}")
def api_delete_ignored_system(system_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute("DELETE FROM ignored_systems WHERE system_id = ?", (system_id,))
    return {"ok": True, "system_id": system_id}


# ---------------- Admin Endpoints ----------------
@app.get("/api/admin/logs")
def api_admin_logs(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    return get_refresh_logs(limit=limit)


@app.get("/api/admin/changelog")
def api_admin_changelog() -> dict[str, Any]:
    if not CHANGELOG_PATH.exists():
        return {"raw": "", "sections": []}
    raw = CHANGELOG_PATH.read_text(encoding="utf-8")
    sections: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("## "):
            if cur:
                sections.append(cur)
            cur = {"title": s[3:].strip(), "items": []}
        elif s.startswith("- ") and cur is not None:
            cur["items"].append(s[2:].strip())
    if cur:
        sections.append(cur)
    return {"raw": raw, "sections": sections}


@app.post("/api/admin/sov-refresh")
def api_admin_sov_refresh(force: bool = Query(False)) -> dict[str, Any]:
    started_dt = dt.datetime.now(dt.timezone.utc)
    res = fetch_and_save_sov(force=force)
    finished_dt = dt.datetime.now(dt.timezone.utc)
    status = "partial" if res.get("warning") else "ok"
    insert_refresh_log(
        started_at=started_dt.isoformat(),
        finished_at=finished_dt.isoformat(),
        duration_ms=int((finished_dt - started_dt).total_seconds() * 1000),
        trigger_type="sov_force_sync" if force else "sov_sync",
        status=status,
        stage="fetching_sov",
        http_status=res.get("http_status"),
        error_message=res.get("warning"),
        sov_systems_count=int(res.get("sov_systems", 0)),
    )
    return res


class AllianceLabelPayload(BaseModel):
    alliance_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=120)
    ticker: str = Field(default="", max_length=16)


@app.post("/api/admin/alliances")
def api_admin_upsert_alliance(payload: AllianceLabelPayload) -> dict[str, Any]:
    if payload.alliance_id <= 0 or not payload.name.strip():
        raise HTTPException(status_code=400, detail="alliance_id and name are required.")
    return upsert_alliance(payload.alliance_id, payload.name, payload.ticker)


class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Any) -> Response:
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


# Static files & SPA fallback
app.mount("/static", NoCacheStaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def spa_root() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/{full_path:path}")
def spa_fallback(full_path: str) -> FileResponse:
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not found")
    candidate = (STATIC_DIR / full_path).resolve()
    if not candidate.is_relative_to(STATIC_DIR_RESOLVED):
        raise HTTPException(status_code=404, detail="Not found")
    if candidate.exists() and candidate.is_file():
        return FileResponse(str(candidate), headers={"Cache-Control": "no-cache"})
    return FileResponse(str(STATIC_DIR / "index.html"), headers={"Cache-Control": "no-cache"})
