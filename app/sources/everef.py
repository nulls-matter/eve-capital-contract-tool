from __future__ import annotations

import csv
import datetime as dt
import io
import json
import logging
import tarfile

import httpx

from app.config import EVEREF_ARCHIVE_PATH, EVEREF_CONTRACTS_URL, USER_AGENT
from app.sources.base import (
    ContractSource,
    RawContract,
    RawContractItem,
    SnapshotResult,
    UpdateCheckResult,
)

logger = logging.getLogger(__name__)

MIN_VALID_ARCHIVE_BYTES = 10_000


def _to_int(val: str | None) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except ValueError:
        return None


def _to_float(val: str | None, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _millis_to_iso(millis_str: str | None) -> str | None:
    if not millis_str:
        return None
    try:
        ms = int(millis_str)
        return dt.datetime.fromtimestamp(ms / 1000.0, tz=dt.timezone.utc).isoformat()
    except Exception:
        return None


class EveRefContractSource(ContractSource):
    name = "everef"

    def __init__(self, url: str = EVEREF_CONTRACTS_URL) -> None:
        self.url = url

    def check_update(self, local_version: str | None) -> UpdateCheckResult:
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
                resp = client.head(self.url)
                resp.raise_for_status()
            remote_millis = resp.headers.get("x-bz-info-src_last_modified_millis")
            content_len_str = resp.headers.get("content-length")
            content_len = int(content_len_str) if content_len_str and content_len_str.isdigit() else None
            remote_ver = remote_millis or resp.headers.get("etag") or resp.headers.get("last-modified")
            remote_empty = content_len is not None and content_len < MIN_VALID_ARCHIVE_BYTES
            update_available = (not remote_empty) and bool(remote_ver and (not local_version or remote_ver != local_version))
            return UpdateCheckResult(
                update_available=update_available,
                remote_version=remote_ver,
                local_version=local_version,
                remote_timestamp=_millis_to_iso(remote_millis),
                content_length=content_len,
                remote_empty=remote_empty,
            )
        except Exception as exc:
            logger.warning("Failed to check EVE Ref update: %s", exc)
            return UpdateCheckResult(
                update_available=False,
                local_version=local_version,
                error=str(exc),
            )

    def fetch_contracts(self, dread_type_ids: set[int]) -> SnapshotResult:
        logger.info("Downloading EVE Ref contracts archive: %s", self.url)
        tmp_path = EVEREF_ARCHIVE_PATH.with_suffix(".bz2.tmp")
        remote_millis: str | None = None
        content_len: int | None = None

        scrape_start: str | None = None
        scrape_end: str | None = None
        total_public = 0
        item_exchange_map: dict[int, RawContract] = {}
        dread_contracts: dict[int, RawContract] = {}

        try:
            with httpx.Client(timeout=180.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
                with client.stream("GET", self.url) as resp:
                    resp.raise_for_status()
                    remote_millis = resp.headers.get("x-bz-info-src_last_modified_millis") or resp.headers.get("etag")
                    cl = resp.headers.get("content-length")
                    content_len = int(cl) if cl and cl.isdigit() else None
                    with open(tmp_path, "wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=262144):
                            fh.write(chunk)
            tmp_path.replace(EVEREF_ARCHIVE_PATH)

            # Single-pass bzip2 decompression (meta.json -> contracts.csv -> contract_items.csv -> dynamic_items)
            with tarfile.open(EVEREF_ARCHIVE_PATH, mode="r:bz2") as tf:
                meta_member = tf.getmember("meta.json")
                mf = tf.extractfile(meta_member)
                if mf:
                    meta = json.loads(mf.read().decode("utf-8"))
                    scrape_start = meta.get("scrape_start")
                    scrape_end = meta.get("scrape_end")

                contracts_member = tf.getmember("contracts.csv")
                cf = tf.extractfile(contracts_member)
                if cf:
                    text_stream = io.TextIOWrapper(cf, encoding="utf-8", newline="")
                    for row in csv.DictReader(text_stream):
                        total_public += 1
                        ctype = (row.get("type") or "").strip()
                        if ctype != "item_exchange":
                            continue
                        cid = _to_int(row.get("contract_id"))
                        if cid is None:
                            continue
                        item_exchange_map[cid] = RawContract(
                            contract_id=cid,
                            type=ctype,
                            title=(row.get("title") or "").strip(),
                            price=_to_float(row.get("price")),
                            volume=_to_float(row.get("volume")),
                            date_issued=(row.get("date_issued") or "").strip(),
                            date_expired=(row.get("date_expired") or "").strip(),
                            region_id=_to_int(row.get("region_id")),
                            system_id=_to_int(row.get("system_id")),
                            start_location_id=_to_int(row.get("start_location_id")),
                            station_id=_to_int(row.get("station_id")),
                        )

                # Collect compact tuples for item_exchange contracts in one scan while tracking dread contracts
                raw_items_by_cid: dict[int, list[tuple[int, int, bool, bool, int | None, int | None, int | None]]] = {}
                dread_cids: set[int] = set()
                items_member = tf.getmember("contract_items.csv")
                itf = tf.extractfile(items_member)
                if itf:
                    text_stream = io.TextIOWrapper(itf, encoding="utf-8", newline="")
                    for row in csv.DictReader(text_stream):
                        cid = _to_int(row.get("contract_id"))
                        if cid is None or cid not in item_exchange_map:
                            continue
                        is_inc = (row.get("is_included") or "").strip().lower() == "true"
                        is_bpc = (row.get("is_blueprint_copy") or "").strip().lower() == "true"
                        tid = _to_int(row.get("type_id")) or 0
                        qty = _to_int(row.get("quantity")) or 1
                        if is_inc and tid in dread_type_ids:
                            dread_cids.add(cid)
                        lst = raw_items_by_cid.get(cid)
                        tup = (
                            tid,
                            qty,
                            is_inc,
                            is_bpc,
                            _to_int(row.get("material_efficiency")),
                            _to_int(row.get("time_efficiency")),
                            _to_int(row.get("runs")),
                        )
                        if lst is None:
                            raw_items_by_cid[cid] = [tup]
                        else:
                            lst.append(tup)

                for cid in dread_cids:
                    rc = item_exchange_map[cid]
                    for tid, qty, is_inc, is_bpc, me, te, runs in raw_items_by_cid.get(cid, ()):
                        if not is_inc:
                            rc.has_requested_items = True
                        rc.items.append(
                            RawContractItem(
                                type_id=tid,
                                quantity=qty,
                                is_included=is_inc,
                                is_blueprint_copy=is_bpc,
                                material_efficiency=me,
                                time_efficiency=te,
                                runs=runs,
                            )
                        )
                    dread_contracts[cid] = rc
                raw_items_by_cid.clear()

                if dread_contracts:
                    try:
                        dyn_member = tf.getmember("contract_dynamic_items.csv")
                        df = tf.extractfile(dyn_member)
                        if df:
                            text_stream = io.TextIOWrapper(df, encoding="utf-8", newline="")
                            for row in csv.DictReader(text_stream):
                                cid = _to_int(row.get("contract_id"))
                                if cid is not None and cid in dread_contracts:
                                    dread_contracts[cid].has_abyssal = True
                    except KeyError:
                        pass
        finally:
            tmp_path.unlink(missing_ok=True)
            EVEREF_ARCHIVE_PATH.unlink(missing_ok=True)

        logger.info(
            "EVE Ref single-pass scan: %d total contracts, %d item_exchange, %d with capital hulls",
            total_public,
            len(item_exchange_map),
            len(dread_contracts),
        )

        return SnapshotResult(
            source_name=self.name,
            scrape_start=scrape_start,
            scrape_end=scrape_end,
            remote_version=remote_millis,
            content_length=content_len,
            total_public_contracts=total_public,
            item_exchange_contracts=len(item_exchange_map),
            contracts=list(dread_contracts.values()),
        )
