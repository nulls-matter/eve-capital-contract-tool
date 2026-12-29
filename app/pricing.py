from __future__ import annotations

import datetime as dt
import logging
import statistics
from collections import defaultdict
from typing import Any

from app.db import get_conn

logger = logging.getLogger(__name__)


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


def compute_trend(current_avg: float | None, hist_avg: float | None) -> tuple[str | None, float | None]:
    """Compare current average to 30d historical average.

    Returns (direction, pct_change):
      - "up"   when pct_change > +5%
      - "down" when pct_change < -5%
      - "flat" otherwise
      - (None, None) when either price is unavailable
    """
    if current_avg is None or hist_avg is None or hist_avg <= 0:
        return None, None
    pct = ((current_avg - hist_avg) / hist_avg) * 100.0
    if pct > 5.0:
        return "up", pct
    if pct < -5.0:
        return "down", pct
    return "flat", pct


def compute_hull_stats_from_samples(
    samples: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Pure function for computing average/median/min/max hull price with outlier filtering.

    Rules:
    - Any sample with implied_hull_price <= 0 is marked outlier ("Non-positive implied price").
    - If >= 3 positive samples exist, compute median; mark any outside [0.25*median, 3.0*median]
      as outliers so troll/scam contracts don't skew the average.
    """
    annotated: list[dict[str, Any]] = []
    positive_vals: list[float] = []

    for s in samples:
        copy = dict(s)
        val = float(copy["implied_hull_price"])
        if val <= 0:
            copy["is_outlier"] = True
            copy["outlier_reason"] = "Non-positive implied price"
        else:
            copy["is_outlier"] = False
            copy["outlier_reason"] = None
            positive_vals.append(val)
        annotated.append(copy)

    if len(positive_vals) >= 3:
        med = statistics.median(positive_vals)
        low_bound = 0.25 * med
        high_bound = 3.0 * med
        for copy in annotated:
            if copy["is_outlier"]:
                continue
            val = float(copy["implied_hull_price"])
            if val < low_bound:
                copy["is_outlier"] = True
                copy["outlier_reason"] = "Below 0.25× median"
            elif val > high_bound:
                copy["is_outlier"] = True
                copy["outlier_reason"] = "Above 3.0× median"

    included_vals = [float(s["implied_hull_price"]) for s in annotated if not s["is_outlier"]]
    outlier_count = sum(1 for s in annotated if s["is_outlier"])

    if included_vals:
        stats = {
            "avg_hull_price": sum(included_vals) / len(included_vals),
            "median_hull_price": statistics.median(included_vals),
            "min_hull_price": min(included_vals),
            "max_hull_price": max(included_vals),
            "sample_count": len(included_vals),
            "outlier_count": outlier_count,
        }
    else:
        stats = {
            "avg_hull_price": None,
            "median_hull_price": None,
            "min_hull_price": None,
            "max_hull_price": None,
            "sample_count": 0,
            "outlier_count": outlier_count,
        }

    return stats, annotated


def update_historical_pricing(
    snapshot_at: str,
    hull_stats_rows: list[tuple[Any, ...]],
    hull_sample_rows: list[tuple[Any, ...]],
    contract_expiry_map: dict[int, str | None],
) -> dict[str, int]:
    """Persist snapshot-level hull history and unique contract lifecycle tracking."""
    snap_dt = _parse_iso(snapshot_at) or dt.datetime.now(dt.timezone.utc)

    # 1. Per-pull summary rows (only when sample_count > 0)
    history_rows = [
        (
            snapshot_at,
            r[0],  # type_id
            r[2],  # avg_hull_price
            r[3],  # median_hull_price
            r[4],  # min_hull_price
            r[5],  # max_hull_price
            r[6],  # sample_count
            r[7],  # outlier_count
        )
        for r in hull_stats_rows
        if r[6] > 0
    ]

    # 2. Unique contract tracking + likely-filled detection
    current_cids = {int(s[0]) for s in hull_sample_rows}
    upsert_contracts = [
        (
            int(s[0]),  # contract_id
            int(s[1]),  # type_id
            float(s[2]),  # contract_price
            float(s[3]),  # extras_value
            float(s[4]),  # implied_hull_price
            int(s[5]),  # is_outlier
            snapshot_at,  # first_seen_at
            snapshot_at,  # last_seen_at
            contract_expiry_map.get(int(s[0])),  # date_expired
        )
        for s in hull_sample_rows
    ]

    disappeared_early = 0
    expired = 0

    with get_conn() as conn:
        if history_rows:
            conn.executemany(
                """
                INSERT INTO hull_price_history (
                    snapshot_at, type_id, avg_hull_price, median_hull_price,
                    min_hull_price, max_hull_price, sample_count, outlier_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_at, type_id) DO UPDATE SET
                    avg_hull_price = excluded.avg_hull_price,
                    median_hull_price = excluded.median_hull_price,
                    min_hull_price = excluded.min_hull_price,
                    max_hull_price = excluded.max_hull_price,
                    sample_count = excluded.sample_count,
                    outlier_count = excluded.outlier_count
                """,
                history_rows,
            )

        if upsert_contracts:
            conn.executemany(
                """
                INSERT INTO contract_price_history (
                    contract_id, type_id, contract_price, extras_value, implied_hull_price,
                    is_outlier, first_seen_at, last_seen_at, date_expired, status, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL)
                ON CONFLICT(contract_id) DO UPDATE SET
                    contract_price = excluded.contract_price,
                    extras_value = excluded.extras_value,
                    implied_hull_price = excluded.implied_hull_price,
                    is_outlier = excluded.is_outlier,
                    last_seen_at = excluded.last_seen_at,
                    date_expired = COALESCE(excluded.date_expired, contract_price_history.date_expired),
                    status = 'active',
                    resolved_at = NULL
                """,
                upsert_contracts,
            )

        active_rows = conn.execute(
            "SELECT contract_id, date_expired FROM contract_price_history WHERE status = 'active'"
        ).fetchall()
        status_updates = []
        early_cutoff = dt.timedelta(hours=1)
        for ar in active_rows:
            cid = int(ar["contract_id"])
            if cid in current_cids:
                continue
            exp_dt = _parse_iso(ar["date_expired"])
            if exp_dt is not None and snap_dt < (exp_dt - early_cutoff):
                status = "disappeared_early"
                disappeared_early += 1
            else:
                status = "expired"
                expired += 1
            status_updates.append((status, snapshot_at, cid))

        if status_updates:
            conn.executemany(
                "UPDATE contract_price_history SET status = ?, resolved_at = ? WHERE contract_id = ?",
                status_updates,
            )

    return {
        "history_rows": len(history_rows),
        "tracked_contracts": len(upsert_contracts),
        "disappeared_early": disappeared_early,
        "expired": expired,
    }


def compute_30d_historical_stats(now_dt: dt.datetime | None = None) -> dict[int, dict[str, Any]]:
    """Aggregate 30-day rolling unique contract & likely-filled averages per dread hull."""
    ref_dt = now_dt or dt.datetime.now(dt.timezone.utc)
    cutoff_iso = (ref_dt - dt.timedelta(days=30)).isoformat()

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT type_id, implied_hull_price, status, last_seen_at
            FROM contract_price_history
            WHERE is_outlier = 0
            """
        ).fetchall()

    all_vals: dict[int, list[float]] = defaultdict(list)
    filled_vals: dict[int, list[float]] = defaultdict(list)

    for r in rows:
        last_dt = _parse_iso(r["last_seen_at"])
        if last_dt is not None and last_dt.isoformat() < cutoff_iso:
            continue
        tid = int(r["type_id"])
        val = float(r["implied_hull_price"])
        all_vals[tid].append(val)
        if r["status"] == "disappeared_early":
            filled_vals[tid].append(val)

    result: dict[int, dict[str, Any]] = {}
    all_tids = set(all_vals.keys()) | set(filled_vals.keys())
    for tid in all_tids:
        av = all_vals.get(tid, [])
        fv = filled_vals.get(tid, [])
        result[tid] = {
            "hist_30d_avg": (sum(av) / len(av)) if av else None,
            "hist_30d_count": len(av),
            "hist_30d_filled_avg": (sum(fv) / len(fv)) if fv else None,
            "hist_30d_filled_count": len(fv),
        }
    return result


def recalculate_all_valuations(snapshot_at: str | None = None) -> dict[str, Any]:
    """Compute implied dread hull prices, persist 30d history, and update contract valuations."""
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    snap_ts = snapshot_at or now_iso

    with get_conn() as conn:
        janice_rows = conn.execute("SELECT type_id, sell_price FROM janice_prices").fetchall()
        janice_sell: dict[int, float] = {int(r["type_id"]): float(r["sell_price"] or 0.0) for r in janice_rows}

        dread_rows = conn.execute("SELECT type_id FROM dread_hulls").fetchall()
        dread_ids = [int(r["type_id"]) for r in dread_rows]

        contracts_rows = conn.execute(
            """
            SELECT contract_id, price, system_id, station_name, is_npc_station,
                   has_requested_items, primary_dread_type_id, dread_count, date_issued, date_expired
            FROM contracts
            """
        ).fetchall()

        items_rows = conn.execute(
            """
            SELECT contract_id, type_id, quantity, is_included, is_blueprint_copy, is_dread
            FROM contract_items
            """
        ).fetchall()

    items_by_cid: dict[int, list[Any]] = defaultdict(list)
    for r in items_rows:
        items_by_cid[int(r["contract_id"])].append(r)

    contract_expiry_map: dict[int, str | None] = {
        int(c["contract_id"]): c["date_expired"] for c in contracts_rows
    }

    # Step 1: Collect candidate samples per dread hull
    raw_samples_by_dread: dict[int, list[dict[str, Any]]] = defaultdict(list)
    contract_extras: dict[int, float] = {}
    contract_dread_items: dict[int, list[tuple[int, int]]] = {}

    for c in contracts_rows:
        cid = int(c["contract_id"])
        extras = 0.0
        dreads_in_contract: list[tuple[int, int]] = []
        for it in items_by_cid.get(cid, []):
            if not it["is_included"]:
                continue
            tid = int(it["type_id"])
            qty = int(it["quantity"])
            if it["is_dread"]:
                dreads_in_contract.append((tid, qty))
            else:
                unit_price = 0.0 if it["is_blueprint_copy"] else janice_sell.get(tid, 0.0)
                extras += unit_price * qty

        contract_extras[cid] = extras
        contract_dread_items[cid] = dreads_in_contract

        total_dread_qty = sum(q for _, q in dreads_in_contract)
        if total_dread_qty == 1 and not c["has_requested_items"] and float(c["price"]) > 0:
            hull_tid = dreads_in_contract[0][0]
            implied = float(c["price"]) - extras
            raw_samples_by_dread[hull_tid].append(
                {
                    "contract_id": cid,
                    "type_id": hull_tid,
                    "contract_price": float(c["price"]),
                    "extras_value": extras,
                    "implied_hull_price": implied,
                    "date_issued": c["date_issued"],
                    "system_id": c["system_id"],
                    "station_name": c["station_name"],
                    "is_npc_station": int(c["is_npc_station"]),
                }
            )

    # Step 2: Compute hull stats with outlier filtering
    hull_stats_rows = []
    hull_sample_rows = []
    avg_hull_map: dict[int, float] = {}

    for tid in dread_ids:
        j_sell = janice_sell.get(tid, 0.0)
        stats, annotated = compute_hull_stats_from_samples(raw_samples_by_dread.get(tid, []))
        if stats["avg_hull_price"] is not None:
            avg_hull_map[tid] = float(stats["avg_hull_price"])
        hull_stats_rows.append(
            (
                tid,
                j_sell,
                stats["avg_hull_price"],
                stats["median_hull_price"],
                stats["min_hull_price"],
                stats["max_hull_price"],
                stats["sample_count"],
                stats["outlier_count"],
                now_iso,
            )
        )
        for s in annotated:
            hull_sample_rows.append(
                (
                    s["contract_id"],
                    s["type_id"],
                    s["contract_price"],
                    s["extras_value"],
                    s["implied_hull_price"],
                    1 if s["is_outlier"] else 0,
                    s["outlier_reason"],
                    s["date_issued"],
                    s["system_id"],
                    s["station_name"],
                    s["is_npc_station"],
                )
            )

    # Step 3: Value every contract
    contract_updates = []
    for c in contracts_rows:
        cid = int(c["contract_id"])
        price = float(c["price"])
        extras = contract_extras[cid]
        dreads_in_contract = contract_dread_items[cid]

        hull_val = 0.0
        used_janice = False
        used_calc = False
        used_none = False

        for tid, qty in dreads_in_contract:
            j_sell = janice_sell.get(tid, 0.0)
            if j_sell > 0:
                hull_val += j_sell * qty
                used_janice = True
            elif tid in avg_hull_map:
                hull_val += avg_hull_map[tid] * qty
                used_calc = True
            else:
                used_none = True

        if used_calc:
            source = "calculated"
        elif used_janice and not used_none:
            source = "janice"
        elif used_janice:
            source = "partial"
        else:
            source = "none"

        est_val = hull_val + extras
        if est_val > 0 and source != "none":
            delta_isk: float | None = price - est_val
            delta_pct: float | None = (delta_isk / est_val) * 100.0
        else:
            delta_isk = None
            delta_pct = None

        contract_updates.append((hull_val, source, extras, est_val, delta_isk, delta_pct, cid))

    with get_conn() as conn:
        conn.execute("DELETE FROM hull_price_stats")
        conn.executemany(
            """
            INSERT INTO hull_price_stats (
                type_id, janice_sell_price, avg_hull_price, median_hull_price,
                min_hull_price, max_hull_price, sample_count, outlier_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            hull_stats_rows,
        )

        conn.execute("DELETE FROM hull_price_samples")
        conn.executemany(
            """
            INSERT INTO hull_price_samples (
                contract_id, type_id, contract_price, extras_value, implied_hull_price,
                is_outlier, outlier_reason, date_issued, system_id, station_name, is_npc_station
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            hull_sample_rows,
        )

        conn.executemany(
            """
            UPDATE contracts
            SET hull_value = ?, hull_price_source = ?, extras_value = ?,
                estimated_value = ?, delta_isk = ?, delta_pct = ?
            WHERE contract_id = ?
            """,
            contract_updates,
        )

    hist_stats = update_historical_pricing(
        snapshot_at=snap_ts,
        hull_stats_rows=hull_stats_rows,
        hull_sample_rows=hull_sample_rows,
        contract_expiry_map=contract_expiry_map,
    )

    logger.info(
        "Valuations recalculated: %d contracts, %d hull stats, %d samples (history: %s)",
        len(contract_updates),
        len(hull_stats_rows),
        len(hull_sample_rows),
        hist_stats,
    )
    return {
        "contracts_valued": len(contract_updates),
        "hull_samples": len(hull_sample_rows),
        "hulls_with_avg": len(avg_hull_map),
        "history": hist_stats,
    }
