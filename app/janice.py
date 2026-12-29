from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from typing import Iterable

import httpx

from app.config import (
    ISOTOPE_TYPE_IDS,
    JANICE_API_KEY,
    JANICE_APPRAISAL_BASE,
    JANICE_BASE_URL,
    JANICE_CACHE_TTL_DAYS,
    JITA_MARKET_ID,
    USER_AGENT,
)
from app.db import get_conn

logger = logging.getLogger(__name__)


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _parse_iso(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        parsed = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except Exception:
        return None


def fetch_janice_prices(
    type_ids: set[int],
    market_id: int = JITA_MARKET_ID,
    force: bool = False,
    ttl_days: int = JANICE_CACHE_TTL_DAYS,
) -> dict[str, int]:
    """Fetch Jita immediate prices from Janice REST API v2 in bulk chunks.

    Reuses cached prices in `janice_prices` that are <= `ttl_days` old unless
    `force=True`. Only queries and upserts missing or stale type IDs (and only
    writes rows for batches that succeed).

    Returns stats: {fetched, priced, cached, total_requested, api_calls}.
    """
    target_ids = set(type_ids) | ISOTOPE_TYPE_IDS
    if not target_ids:
        return {"fetched": 0, "priced": 0, "cached": 0, "total_requested": 0, "api_calls": 0}

    if not JANICE_API_KEY:
        logger.warning("JANICE_API_KEY is not configured; skipping Janice pricing.")
        return {"fetched": 0, "priced": 0, "cached": 0, "total_requested": len(target_ids), "api_calls": 0}

    now_dt = dt.datetime.now(dt.timezone.utc)
    cutoff_dt = now_dt - dt.timedelta(days=ttl_days)

    fresh_ids: set[int] = set()
    if not force:
        placeholders = ",".join("?" for _ in target_ids)
        with get_conn() as conn:
            cached_rows = conn.execute(
                f"SELECT type_id, updated_at FROM janice_prices WHERE type_id IN ({placeholders})",
                tuple(target_ids),
            ).fetchall()
        for r in cached_rows:
            ts = _parse_iso(r["updated_at"])
            if ts is not None and ts >= cutoff_dt:
                fresh_ids.add(int(r["type_id"]))

    stale_or_missing_ids = target_ids - fresh_ids
    if not stale_or_missing_ids:
        logger.info("Janice cache hit: all %d items are fresh (<= %dd old); 0 API calls", len(fresh_ids), ttl_days)
        return {
            "fetched": 0,
            "priced": 0,
            "cached": len(fresh_ids),
            "total_requested": len(target_ids),
            "api_calls": 0,
        }

    # Look up item names from inv_types ONLY for stale/missing items
    placeholders = ",".join("?" for _ in stale_or_missing_ids)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT type_id, name FROM inv_types WHERE type_id IN ({placeholders})",
            tuple(stale_or_missing_ids),
        ).fetchall()

    name_to_tids: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        name = (r["name"] or "").strip()
        if name:
            name_to_tids[name].append(int(r["type_id"]))

    names = sorted(name_to_tids.keys())
    if not names:
        return {
            "fetched": 0,
            "priced": 0,
            "cached": len(fresh_ids),
            "total_requested": len(target_ids),
            "api_calls": 0,
        }

    url = f"{JANICE_BASE_URL}/pricer?market={market_id}"
    headers = {
        "X-ApiKey": JANICE_API_KEY,
        "Content-Type": "text/plain; charset=utf-8",
        "User-Agent": USER_AGENT,
    }

    results: dict[int, dict[str, float]] = {}
    succeeded_tids: set[int] = set()
    api_calls = 0
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        for batch in _chunks(names, 200):
            payload = "\n".join(batch)
            api_calls += 1
            try:
                resp = client.post(url, headers=headers, content=payload.encode("utf-8"))
                resp.raise_for_status()
                entries = resp.json()
            except Exception as exc:
                logger.error("Janice pricer batch failed (%d items): %s", len(batch), exc)
                continue

            if not isinstance(entries, list):
                continue

            for name in batch:
                succeeded_tids.update(name_to_tids.get(name, ()))

            for entry in entries:
                item_type = entry.get("itemType") or {}
                tid = item_type.get("eid")
                if not isinstance(tid, int):
                    continue
                imm = entry.get("immediatePrices") or {}
                results[tid] = {
                    "sell_price": float(imm.get("sellPrice") or 0.0),
                    "buy_price": float(imm.get("buyPrice") or 0.0),
                    "split_price": float(imm.get("splitPrice") or 0.0),
                }

    # Upsert ONLY type IDs from succeeded batches so failed batches keep existing cached prices
    if succeeded_tids:
        now_iso = now_dt.isoformat()
        upsert_rows = []
        for tid in succeeded_tids:
            p = results.get(tid, {"sell_price": 0.0, "buy_price": 0.0, "split_price": 0.0})
            upsert_rows.append((tid, p["sell_price"], p["buy_price"], p["split_price"], now_iso))

        with get_conn() as conn:
            conn.executemany(
                """
                INSERT INTO janice_prices (type_id, sell_price, buy_price, split_price, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(type_id) DO UPDATE SET
                    sell_price = excluded.sell_price,
                    buy_price = excluded.buy_price,
                    split_price = excluded.split_price,
                    updated_at = excluded.updated_at
                """,
                upsert_rows,
            )

    logger.info(
        "Janice sync (market=%d, force=%s, ttl=%dd): %d fetched (%d priced, %d API calls), %d cached",
        market_id,
        force,
        ttl_days,
        len(succeeded_tids),
        len(results),
        api_calls,
        len(fresh_ids),
    )
    return {
        "fetched": len(succeeded_tids),
        "priced": len(results),
        "cached": len(fresh_ids),
        "total_requested": len(target_ids),
        "api_calls": api_calls,
    }


def load_janice_sell_prices() -> dict[int, float]:
    with get_conn() as conn:
        rows = conn.execute("SELECT type_id, sell_price FROM janice_prices").fetchall()
        return {int(r["type_id"]): float(r["sell_price"] or 0.0) for r in rows}


def create_janice_appraisal(items_text: str, market_id: int = JITA_MARKET_ID) -> dict[str, str]:
    """Create a persistent Janice appraisal page for the given item list."""
    if not JANICE_API_KEY:
        raise RuntimeError("JANICE_API_KEY is not configured.")
    url = f"{JANICE_BASE_URL}/appraisal?market={market_id}&persist=true"
    headers = {
        "X-ApiKey": JANICE_API_KEY,
        "Content-Type": "text/plain; charset=utf-8",
        "User-Agent": USER_AGENT,
    }
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.post(url, headers=headers, content=items_text.encode("utf-8"))
        resp.raise_for_status()
        data = resp.json()
    code = str(data.get("code") or "")
    if not code:
        raise RuntimeError("Janice did not return an appraisal code.")
    return {
        "code": code,
        "url": f"{JANICE_APPRAISAL_BASE}/{code}",
    }
