from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any

import httpx

from app.config import EVEREF_STRUCTURES_PATH, EVEREF_STRUCTURES_URL, USER_AGENT
from app.db import get_conn, get_meta, set_meta

logger = logging.getLogger(__name__)


def _remote_version_from_headers(headers: Any) -> str | None:
    return headers.get("x-bz-info-src_last_modified_millis") or headers.get("etag")


def fetch_and_save_structures(force: bool = False) -> tuple[dict[int, tuple[int | None, str | None]], dict[str, Any]]:
    """Conditionally download EVE Ref public structures dump and apply incremental diff to SQLite.

    Returns (struct_map, info) where struct_map maps structure_id -> (solar_system_id, name).
    Falls back gracefully to cached SQLite table on network failure.
    """
    try:
        local_ver = get_meta("structures_remote_version")
        with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
            remote_ver: str | None = None
            if not force:
                head = client.head(EVEREF_STRUCTURES_URL)
                head.raise_for_status()
                remote_ver = _remote_version_from_headers(head.headers)
                if remote_ver and local_ver and remote_ver == local_ver:
                    cached = load_structures()
                    if cached:
                        logger.info("Structures dump unchanged (%s); skipping download (%d cached)", remote_ver, len(cached))
                        return cached, {
                            "skipped": True,
                            "changed": False,
                            "total": len(cached),
                            "added": 0,
                            "updated": 0,
                            "removed": 0,
                        }

            resp = client.get(EVEREF_STRUCTURES_URL)
            resp.raise_for_status()
            remote_ver = _remote_version_from_headers(resp.headers) or remote_ver
            raw = resp.content

        EVEREF_STRUCTURES_PATH.write_bytes(raw)
        data = json.loads(raw)

        new_map: dict[int, tuple[int | None, int | None, str | None, int]] = {}
        struct_map: dict[int, tuple[int | None, str | None]] = {}
        for k, info in data.items():
            try:
                sid = int(k)
            except (TypeError, ValueError):
                continue
            if not isinstance(info, dict):
                continue
            sys_id = info.get("solar_system_id")
            sys_id_int = int(sys_id) if isinstance(sys_id, int) else None
            reg_id = info.get("region_id")
            reg_id_int = int(reg_id) if isinstance(reg_id, int) else None
            name = (info.get("name") or "").strip() or None
            is_pub = 1 if info.get("is_public_structure") else 0
            new_map[sid] = (sys_id_int, reg_id_int, name, is_pub)
            struct_map[sid] = (sys_id_int, name)

        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        added = 0
        updated = 0
        removed = 0

        with get_conn() as conn:
            existing_rows = conn.execute(
                "SELECT structure_id, solar_system_id, region_id, name, is_public FROM structures"
            ).fetchall()
            existing_map: dict[int, tuple[int | None, int | None, str | None, int]] = {
                int(r["structure_id"]): (
                    int(r["solar_system_id"]) if r["solar_system_id"] is not None else None,
                    int(r["region_id"]) if r["region_id"] is not None else None,
                    r["name"] or None,
                    int(r["is_public"]),
                )
                for r in existing_rows
            }

            removed_ids = set(existing_map.keys()) - set(new_map.keys())
            removed = len(removed_ids)
            if removed_ids:
                conn.executemany(
                    "DELETE FROM structures WHERE structure_id = ?",
                    [(sid,) for sid in removed_ids],
                )

            upsert_rows = []
            for sid, vals in new_map.items():
                prev = existing_map.get(sid)
                if prev is None:
                    added += 1
                    upsert_rows.append((sid, vals[0], vals[1], vals[2], vals[3], now_iso))
                elif prev != vals:
                    updated += 1
                    upsert_rows.append((sid, vals[0], vals[1], vals[2], vals[3], now_iso))

            if upsert_rows:
                conn.executemany(
                    """
                    INSERT INTO structures (structure_id, solar_system_id, region_id, name, is_public, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(structure_id) DO UPDATE SET
                        solar_system_id = excluded.solar_system_id,
                        region_id = excluded.region_id,
                        name = excluded.name,
                        is_public = excluded.is_public,
                        updated_at = excluded.updated_at
                    """,
                    upsert_rows,
                )

        if remote_ver:
            set_meta("structures_remote_version", remote_ver)
        set_meta("structures_updated_at", now_iso)
        logger.info(
            "Structures diff: %d total (+%d added, ~%d updated, -%d removed)",
            len(new_map),
            added,
            updated,
            removed,
        )
        return struct_map, {
            "skipped": False,
            "changed": bool(added or updated or removed),
            "total": len(new_map),
            "added": added,
            "updated": updated,
            "removed": removed,
        }
    except Exception as exc:
        logger.warning("Failed to fetch EVE Ref structures dump (using cached table): %s", exc)
        cached = load_structures()
        return cached, {
            "skipped": False,
            "changed": False,
            "total": len(cached),
            "added": 0,
            "updated": 0,
            "removed": 0,
            "error": str(exc),
        }


def load_structures() -> dict[int, tuple[int | None, str | None]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT structure_id, solar_system_id, name FROM structures").fetchall()
        return {
            int(r["structure_id"]): (
                int(r["solar_system_id"]) if r["solar_system_id"] is not None else None,
                r["name"] or None,
            )
            for r in rows
        }
