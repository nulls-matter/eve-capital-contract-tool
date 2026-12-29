from __future__ import annotations

import datetime as dt
import logging
from typing import Any

import httpx

from app.config import EVEREF_INCURSIONS_URL, USER_AGENT
from app.db import get_conn, get_meta, set_meta

logger = logging.getLogger(__name__)


def _remote_version_from_headers(headers: Any) -> str | None:
    return headers.get("x-bz-info-src_last_modified_millis") or headers.get("etag")


def fetch_and_save_incursions(force: bool = False) -> tuple[set[int], dict[str, Any]]:
    """Conditionally fetch active EVE incursions from EVE Ref data dump and diff SQLite."""
    try:
        local_ver = get_meta("incursions_remote_version")
        with httpx.Client(timeout=20.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
            remote_ver: str | None = None
            if not force:
                head = client.head(EVEREF_INCURSIONS_URL)
                head.raise_for_status()
                remote_ver = _remote_version_from_headers(head.headers)
                if remote_ver and local_ver and remote_ver == local_ver:
                    cached = load_incursions()
                    logger.info("Incursions dump unchanged (%s); skipping download (%d cached)", remote_ver, len(cached))
                    return cached, {
                        "skipped": True,
                        "changed": False,
                        "total": len(cached),
                        "added": 0,
                        "removed": 0,
                    }

            resp = client.get(EVEREF_INCURSIONS_URL)
            resp.raise_for_status()
            remote_ver = _remote_version_from_headers(resp.headers) or remote_ver
            data = resp.json()

        infested: set[int] = set()
        for inc in data:
            for sys_id in inc.get("infested_solar_systems", []):
                if isinstance(sys_id, int):
                    infested.add(sys_id)

        existing = load_incursions()
        to_add = infested - existing
        to_remove = existing - infested

        with get_conn() as conn:
            if to_remove:
                conn.executemany("DELETE FROM incursions WHERE system_id = ?", [(sid,) for sid in to_remove])
            if to_add:
                conn.executemany(
                    "INSERT OR IGNORE INTO incursions (system_id) VALUES (?)",
                    [(sid,) for sid in to_add],
                )

        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
        if remote_ver:
            set_meta("incursions_remote_version", remote_ver)
        set_meta("incursions_updated_at", now_iso)
        logger.info(
            "Incursions diff: %d infested systems (+%d added, -%d removed) across %d incursions",
            len(infested),
            len(to_add),
            len(to_remove),
            len(data),
        )
        return infested, {
            "skipped": False,
            "changed": bool(to_add or to_remove),
            "total": len(infested),
            "added": len(to_add),
            "removed": len(to_remove),
        }
    except Exception as exc:
        logger.warning("Failed to fetch EVE Ref incursions dump (keeping cached set): %s", exc)
        cached = load_incursions()
        return cached, {
            "skipped": False,
            "changed": False,
            "total": len(cached),
            "added": 0,
            "removed": 0,
            "error": str(exc),
        }


def load_incursions() -> set[int]:
    with get_conn() as conn:
        rows = conn.execute("SELECT system_id FROM incursions").fetchall()
        return {r["system_id"] for r in rows}
