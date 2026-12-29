from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any

import httpx

from app.config import EVEREF_SOV_PATH, EVEREF_SOV_URL, USER_AGENT
from app.db import get_conn, get_meta, set_meta

logger = logging.getLogger(__name__)


def _remote_version_from_headers(headers: Any) -> str | None:
    return headers.get("x-bz-info-src_last_modified_millis") or headers.get("etag")


def fetch_and_save_sov(force: bool = False) -> dict[str, Any]:
    """Conditionally download EVE Ref sovereignty map dump (100% offline/no ESI calls).

    Checks `x-bz-info-src_last_modified_millis` via HEAD and skips unchanged pulls unless
    `force=True`. When updated, applies an incremental SQLite diff to `system_sov`.
    """
    sov_systems = 0
    unique_alliances = 0
    http_status: int | None = None
    warning: str | None = None
    skipped = False
    changed = False
    added = 0
    updated = 0
    removed = 0

    try:
        local_ver = get_meta("sov_remote_version")
        with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
            remote_ver: str | None = None
            if not force:
                head = client.head(EVEREF_SOV_URL)
                http_status = head.status_code
                head.raise_for_status()
                remote_ver = _remote_version_from_headers(head.headers)
                if remote_ver and local_ver and remote_ver == local_ver:
                    with get_conn() as conn:
                        existing_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM system_sov").fetchone()["c"])
                    if existing_cnt > 0:
                        skipped = True
                        sov_systems = existing_cnt
                        logger.info("Sov dump unchanged (%s); skipping download (%d cached)", remote_ver, existing_cnt)

            if not skipped:
                resp = client.get(EVEREF_SOV_URL)
                http_status = resp.status_code
                resp.raise_for_status()
                remote_ver = _remote_version_from_headers(resp.headers) or remote_ver
                raw = resp.content
                EVEREF_SOV_PATH.write_bytes(raw)
                data = json.loads(raw)

                new_map: dict[int, tuple[int | None, int | None, int | None]] = {}
                alliance_ids: set[int] = set()
                for entry in data:
                    if not isinstance(entry, dict):
                        continue
                    sys_id = entry.get("system_id")
                    if not isinstance(sys_id, int):
                        continue
                    aid = entry.get("alliance_id") if isinstance(entry.get("alliance_id"), int) else None
                    cid = entry.get("corporation_id") if isinstance(entry.get("corporation_id"), int) else None
                    fid = entry.get("faction_id") if isinstance(entry.get("faction_id"), int) else None
                    if aid is not None or fid is not None:
                        new_map[sys_id] = (aid, cid, fid)
                        if aid is not None:
                            alliance_ids.add(aid)

                with get_conn() as conn:
                    existing_rows = conn.execute(
                        "SELECT system_id, alliance_id, corporation_id, faction_id FROM system_sov"
                    ).fetchall()
                    existing_map: dict[int, tuple[int | None, int | None, int | None]] = {
                        int(r["system_id"]): (
                            int(r["alliance_id"]) if r["alliance_id"] is not None else None,
                            int(r["corporation_id"]) if r["corporation_id"] is not None else None,
                            int(r["faction_id"]) if r["faction_id"] is not None else None,
                        )
                        for r in existing_rows
                    }

                    removed_ids = set(existing_map.keys()) - set(new_map.keys())
                    removed = len(removed_ids)
                    if removed_ids:
                        conn.executemany(
                            "DELETE FROM system_sov WHERE system_id = ?",
                            [(sid,) for sid in removed_ids],
                        )

                    upsert_rows = []
                    for sid, vals in new_map.items():
                        prev = existing_map.get(sid)
                        if prev is None:
                            added += 1
                            upsert_rows.append((sid, vals[0], vals[1], vals[2]))
                        elif prev != vals:
                            updated += 1
                            upsert_rows.append((sid, vals[0], vals[1], vals[2]))

                    if upsert_rows:
                        conn.executemany(
                            """
                            INSERT INTO system_sov (system_id, alliance_id, corporation_id, faction_id)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(system_id) DO UPDATE SET
                                alliance_id = excluded.alliance_id,
                                corporation_id = excluded.corporation_id,
                                faction_id = excluded.faction_id
                            """,
                            upsert_rows,
                        )

                now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
                if remote_ver:
                    set_meta("sov_remote_version", remote_ver)
                set_meta("sov_updated_at", now_iso)
                sov_systems = len(new_map)
                unique_alliances = len(alliance_ids)
                changed = bool(added or updated or removed)
                logger.info(
                    "Sov diff: %d systems (+%d added, ~%d updated, -%d removed), %d alliances",
                    sov_systems,
                    added,
                    updated,
                    removed,
                    unique_alliances,
                )
    except httpx.HTTPStatusError as exc:
        http_status = exc.response.status_code
        warning = f"EVE Ref sov dump HTTP {http_status}"
        logger.warning(warning)
    except Exception as exc:
        warning = f"EVE Ref sov dump failed: {exc}"
        logger.warning(warning)

    with get_conn() as conn:
        if sov_systems == 0:
            sov_systems = int(conn.execute("SELECT COUNT(*) AS c FROM system_sov").fetchone()["c"])
        if unique_alliances == 0:
            unique_alliances = int(
                conn.execute(
                    "SELECT COUNT(DISTINCT alliance_id) AS c FROM system_sov WHERE alliance_id IS NOT NULL"
                ).fetchone()["c"]
            )
        cached = int(conn.execute("SELECT COUNT(*) AS c FROM alliances").fetchone()["c"])

    return {
        "sov_systems": sov_systems,
        "unique_alliances": unique_alliances,
        "alliances_cached": cached,
        "alliances_missing": max(0, unique_alliances - cached),
        "http_status": http_status if (http_status and http_status >= 400) else None,
        "warning": warning,
        "skipped": skipped,
        "changed": changed,
        "added": added,
        "updated": updated,
        "removed": removed,
    }


def upsert_alliance(alliance_id: int, name: str, ticker: str = "") -> dict[str, Any]:
    """Store an alliance name & ticker in the local SQLite cache (offline, no ESI)."""
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    clean_name = name.strip()
    clean_ticker = ticker.strip()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO alliances (alliance_id, name, ticker, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(alliance_id) DO UPDATE SET
                name = excluded.name,
                ticker = excluded.ticker,
                updated_at = excluded.updated_at
            """,
            (int(alliance_id), clean_name, clean_ticker, now_iso),
        )
    return {
        "alliance_id": int(alliance_id),
        "name": clean_name,
        "ticker": clean_ticker,
        "updated_at": now_iso,
    }


def load_sov_labels() -> dict[int, str]:
    """Return mapping of system_id -> 'Alliance Name <TICKER>' (or 'Alliance #<id>' when uncached)."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT s.system_id, s.alliance_id, a.name, a.ticker
            FROM system_sov s
            LEFT JOIN alliances a ON a.alliance_id = s.alliance_id
            WHERE s.alliance_id IS NOT NULL
            """
        ).fetchall()

    labels: dict[int, str] = {}
    for r in rows:
        sid = int(r["system_id"])
        aid = int(r["alliance_id"])
        name = (r["name"] or "").strip()
        ticker = (r["ticker"] or "").strip()
        if name and ticker:
            labels[sid] = f"{name} <{ticker}>"
        elif name:
            labels[sid] = name
        else:
            labels[sid] = f"Alliance #{aid}"
    return labels
