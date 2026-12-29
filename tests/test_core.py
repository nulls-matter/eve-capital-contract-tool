from __future__ import annotations

import math

from app.config import LY_METERS
from app.jump_planner import (
    JumpGraph,
    SystemNode,
    build_dotlan_url,
    calc_hop_fuel,
    calc_max_jump_range,
)
from app.pricing import compute_hull_stats_from_samples
from app.sde import format_eve_security, is_cyno_eligible


def test_eve_security_rounding():
    assert format_eve_security(0.001) == 0.1
    assert format_eve_security(0.049) == 0.1
    assert format_eve_security(0.05) == 0.1
    assert format_eve_security(0.0) == 0.0
    assert format_eve_security(-0.01) == 0.0
    assert format_eve_security(0.449) == 0.4
    assert format_eve_security(0.450) == 0.5
    assert format_eve_security(-0.54) == -0.5
    assert format_eve_security(-0.99) == -1.0


def test_cyno_eligibility():
    assert is_cyno_eligible(10000002, 30000142, 0.95) is False  # Jita highsec
    assert is_cyno_eligible(10000002, 30000144, 0.450) is False  # 0.450 highsec
    assert is_cyno_eligible(10000002, 30000144, 0.449) is True   # 0.4 lowsec
    assert is_cyno_eligible(10000042, 30002537, -0.25) is True   # nullsec
    assert is_cyno_eligible(10000070, 30000001, -1.0) is False   # Pochven excluded
    assert is_cyno_eligible(10000004, 30000001, -1.0) is False   # Jove excluded
    assert is_cyno_eligible(10000001, 30100000, -1.0) is False   # Zarzakh excluded
    assert is_cyno_eligible(11000001, 31000001, -1.0) is False   # Wormhole excluded


def test_jump_range_fuel_and_dotlan_url():
    assert math.isclose(calc_max_jump_range(3.5, 5), 7.0)
    assert math.isclose(calc_max_jump_range(4.0, 5), 8.0)
    assert math.isclose(calc_max_jump_range(3.5, 4), 6.3)
    assert calc_hop_fuel(5.0, 3000.0, 5) == 7500
    assert calc_hop_fuel(5.0, 3000.0, 0) == 15000
    assert LY_METERS == 9_460_000_000_000_000.0

    url = build_dotlan_url("Naglfar Fleet Issue", 5, 5, 4, True, "Amamake", "Rancer")
    assert url == "https://evemaps.dotlan.net/jump/Naglfar_Fleet_Issue,554,S/Amamake:Rancer"

    url_no_s = build_dotlan_url("Revelation", 4, 5, 4, False, "Amamake", "V-3YG7")
    assert url_no_s == "https://evemaps.dotlan.net/jump/Revelation,454/Amamake:V-3YG7"


def test_reverse_dijkstra_prefer_stations_and_incursion_avoidance():
    # Origin (no station) at x=0 -> Target (no station) at x=10
    # Two equal-jump midpoints at x=5:
    #   MidA (no station, y=0) - slightly shorter distance (10.0 LY total)
    #   MidB (HAS NPC station, y=1) - slightly longer (~10.198 LY total)
    nodes = {
        1: SystemNode(1, "Origin", "Test", 0.0, 0.0, 0.0, -0.5, -0.5, True, False),
        2: SystemNode(2, "MidNoSta", "Test", 5.0, 0.0, 0.0, -0.5, -0.5, True, False),
        3: SystemNode(3, "MidSta", "Test", 5.0, 1.0, 0.0, -0.5, -0.5, True, True),
        4: SystemNode(4, "Target", "Test", 10.0, 0.0, 0.0, -0.5, -0.5, True, False),
    }
    g = JumpGraph(max_precompute_ly=8.0)
    g.build_from_nodes(nodes)

    # With prefer_stations=True, MUST pick MidSta (3), and neither Origin nor Target penalized
    cm, nh = g.reverse_dijkstra(4, 7.0, prefer_stations=True, avoid_incursions=False)
    route = g.reconstruct_route(1, 4, cm, nh, 3000.0, 5)
    assert route is not None
    assert route["jumps"] == 2
    assert route["non_station_midpoints"] == 0
    assert [h["name"] for h in route["hops"]] == ["Origin", "MidSta", "Target"]

    # With prefer_stations=False, picks shorter MidNoSta (2)
    cm2, nh2 = g.reverse_dijkstra(4, 7.0, prefer_stations=False, avoid_incursions=False)
    route2 = g.reconstruct_route(1, 4, cm2, nh2, 3000.0, 5)
    assert route2 is not None
    assert [h["name"] for h in route2["hops"]] == ["Origin", "MidNoSta", "Target"]

    # With MidSta in incursion & avoid_incursions=True, must route via MidNoSta even with prefer_stations=True
    cm3, nh3 = g.reverse_dijkstra(4, 7.0, prefer_stations=True, avoid_incursions=True, incursion_systems={3})
    route3 = g.reconstruct_route(1, 4, cm3, nh3, 3000.0, 5, incursion_systems={3})
    assert route3 is not None
    assert route3["jumps"] == 2
    assert route3["non_station_midpoints"] == 1
    assert [h["name"] for h in route3["hops"]] == ["Origin", "MidNoSta", "Target"]

    # Even if Origin itself is in an incursion, you can still jump OUT of it
    cm4, nh4 = g.reverse_dijkstra(4, 7.0, prefer_stations=True, avoid_incursions=True, incursion_systems={1})
    route4 = g.reconstruct_route(1, 4, cm4, nh4, 3000.0, 5, incursion_systems={1})
    assert route4 is not None
    assert [h["name"] for h in route4["hops"]] == ["Origin", "MidSta", "Target"]


def test_skill_clamping_1_to_5(tmp_path, monkeypatch):
    from app import db

    test_db = tmp_path / "test.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    saved = db.save_settings({"jdc": 0, "jfc": 9, "jf": -2})
    assert saved["jdc"] == 1
    assert saved["jfc"] == 5
    assert saved["jf"] == 1


def test_cloak_wcs_constants_and_volume_migration(tmp_path, monkeypatch):
    from app import db, sde
    from app.config import CLOAK_TYPE_IDS, WCS_GROUP_ID

    assert 11370 in CLOAK_TYPE_IDS  # Prototype Cloaking Device I
    assert 11577 in CLOAK_TYPE_IDS  # Improved Cloaking Device II
    assert WCS_GROUP_ID == 315

    # Simulate legacy DB missing inv_types.volume column
    test_db = tmp_path / "legacy.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    with db.get_conn() as conn:
        conn.execute(
            "CREATE TABLE inv_types (type_id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL, name TEXT NOT NULL, published INTEGER NOT NULL)"
        )
        conn.execute("INSERT INTO inv_types VALUES (11370, 330, 'Prototype Cloaking Device I', 1)")
    db.init_db()
    with db.get_conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(inv_types)").fetchall()}
        assert "volume" in cols

    # Populate from minimal temp invTypes.csv
    fake_sde = tmp_path / "sde"
    fake_sde.mkdir()
    (fake_sde / "invTypes.csv").write_text(
        '\ufeff"typeID","groupID","typeName","volume"\n"11370","330","Prototype Cloaking Device I","10.0"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sde, "SDE_DIR", fake_sde)
    updated = sde.ensure_inv_type_volumes()
    assert updated == 1
    with db.get_conn() as conn:
        vol = conn.execute("SELECT volume FROM inv_types WHERE type_id = 11370").fetchone()["volume"]
        assert vol == 10.0


def test_trend_direction_and_threshold():
    from app.pricing import compute_trend

    d, pct = compute_trend(4.3e9, 4.0e9)  # +7.5%
    assert d == "up" and math.isclose(pct, 7.5)

    d, pct = compute_trend(3.7e9, 4.0e9)  # -7.5%
    assert d == "down" and math.isclose(pct, -7.5)

    d, pct = compute_trend(4.2e9, 4.0e9)  # exact +5.0% -> flat
    assert d == "flat" and math.isclose(pct, 5.0)

    d, pct = compute_trend(3.8e9, 4.0e9)  # exact -5.0% -> flat
    assert d == "flat" and math.isclose(pct, -5.0)

    assert compute_trend(None, 4.0e9) == (None, None)
    assert compute_trend(4.0e9, 0.0) == (None, None)


def test_historical_contract_lifecycle_and_30d_stats(tmp_path, monkeypatch):
    import datetime as dt
    from app import db, pricing

    test_db = tmp_path / "hist.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()

    # Pull 1: contract 100 (expires far in future) & contract 200 (expires soon)
    t1 = "2026-12-20T12:00:00+00:00"
    exp_future = "2026-12-30T12:00:00+00:00"
    exp_past = "2026-12-21T11:30:00+00:00"
    stats_rows = [(73787, 0.0, 4.0e9, 4.0e9, 3.8e9, 4.2e9, 2, 0, t1)]
    sample_rows_1 = [
        (100, 73787, 4.2e9, 0.2e9, 4.0e9, 0, None, t1, 30000142, "Sta", 1),
        (200, 73787, 4.4e9, 0.2e9, 4.2e9, 0, None, t1, 30000142, "Sta", 1),
    ]
    res1 = pricing.update_historical_pricing(t1, stats_rows, sample_rows_1, {100: exp_future, 200: exp_past})
    assert res1["history_rows"] == 1
    assert res1["tracked_contracts"] == 2

    # Pull 2: both gone -> 100 is disappeared_early (likely filled), 200 is expired
    t2 = "2026-12-21T12:00:00+00:00"
    res2 = pricing.update_historical_pricing(t2, [], [], {})
    assert res2["disappeared_early"] == 1
    assert res2["expired"] == 1

    with db.get_conn() as conn:
        st100 = conn.execute("SELECT status FROM contract_price_history WHERE contract_id=100").fetchone()["status"]
        st200 = conn.execute("SELECT status FROM contract_price_history WHERE contract_id=200").fetchone()["status"]
    assert st100 == "disappeared_early"
    assert st200 == "expired"

    hist = pricing.compute_30d_historical_stats(now_dt=dt.datetime(2026, 12, 22, 12, 0, tzinfo=dt.timezone.utc))
    assert math.isclose(hist[73787]["hist_30d_avg"], 4.1e9)
    assert hist[73787]["hist_30d_count"] == 2
    assert math.isclose(hist[73787]["hist_30d_filled_avg"], 4.0e9)
    assert hist[73787]["hist_30d_filled_count"] == 1


def test_ensure_dread_factions(tmp_path, monkeypatch):
    from app import db, sde

    test_db = tmp_path / "fac.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    with db.get_conn() as conn:
        conn.executemany(
            "INSERT INTO dread_hulls (type_id, name, group_id, category, faction, base_range_ly, base_fuel_per_ly, isotope_type_id, isotope_name) VALUES (?, ?, ?, ?, '', 3.5, 3000.0, 17888, 'Nitrogen Isotopes')",
            [
                (19726, "Phoenix", 485, "T1"),
                (19724, "Moros", 485, "T1"),
                (19720, "Revelation", 485, "T1"),
                (19722, "Naglfar", 485, "T1"),
                (52907, "Zirnitra", 485, "Pirate"),
            ],
        )
    fake_sde = tmp_path / "sde"
    fake_sde.mkdir()
    (fake_sde / "invTypes.csv").write_text(
        '\ufeff"typeID","raceID"\n'
        '"19726","1"\n'
        '"19724","8"\n'
        '"19720","4"\n'
        '"19722","2"\n'
        '"52907","135"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sde, "SDE_DIR", fake_sde)
    updated = sde.ensure_dread_factions()
    assert updated == 5
    with db.get_conn() as conn:
        facs = {r["name"]: r["faction"] for r in conn.execute("SELECT name, faction FROM dread_hulls").fetchall()}
    assert facs == {
        "Phoenix": "Caldari",
        "Moros": "Gallente",
        "Revelation": "Amarr",
        "Naglfar": "Minmatar",
        "Zirnitra": "Triglavian",
    }


def test_jf_range_and_dual_fuel_formula():
    from app.jump_planner import calc_effective_fuel_per_ly, calc_hop_fuel, calc_max_jump_range

    assert math.isclose(calc_max_jump_range(5.0, 5), 10.0)
    # Standard capital (JFC 5 only): 3000 * 0.5 = 1500/LY
    assert math.isclose(calc_effective_fuel_per_ly(3000.0, jfc=5, jf=4, is_jf=False), 1500.0)
    # Jump Freighter (JFC 5 + JF 4): 8800 * 0.5 * 0.6 = 2640/LY
    assert math.isclose(calc_effective_fuel_per_ly(8800.0, jfc=5, jf=4, is_jf=True), 2640.0)
    assert calc_hop_fuel(5.0, 8800.0, jfc=5, jf=4, is_jf=True) == 13200


def test_collapsed_hull_groups_persistence(tmp_path, monkeypatch):
    from app import db

    test_db = tmp_path / "collapse.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    saved = db.save_settings({"collapsed_hull_groups": ["Carrier", "JF"]})
    assert saved["collapsed_hull_groups"] == ["Carrier", "JF"]
    reloaded = db.get_settings()
    assert reloaded["collapsed_hull_groups"] == ["Carrier", "JF"]


def test_module_vs_stack_item_count():
    from app.config import MODULE_CATEGORY_ID

    items = [
        {"is_included": True, "is_dread": False, "category_id": MODULE_CATEGORY_ID, "type_id": 2364, "quantity": 3},   # 3x Heat Sink II
        {"is_included": True, "is_dread": False, "category_id": 4, "type_id": 17887, "quantity": 25000},                 # 25k Oxygen Isotopes -> 1
        {"is_included": True, "is_dread": False, "category_id": 8, "type_id": 12773, "quantity": 4000},                  # 4k Ammo -> 1
        {"is_included": True, "is_dread": True, "category_id": 6, "type_id": 19720, "quantity": 1},                      # hull excluded
    ]
    non_mod = set()
    mod_cnt = 0
    for it in items:
        if not it["is_included"] or it["is_dread"]:
            continue
        if it["category_id"] == MODULE_CATEGORY_ID:
            mod_cnt += it["quantity"]
        else:
            non_mod.add(it["type_id"])
    assert mod_cnt + len(non_mod) == 5


def test_ignored_systems_routing_avoidance():
    nodes = {
        1: SystemNode(1, "Origin", "Test", 0.0, 0.0, 0.0, -0.5, -0.5, True, True),
        2: SystemNode(2, "BadMid", "Test", 5.0, 0.0, 0.0, -0.5, -0.5, True, True),
        3: SystemNode(3, "SafeMid", "Test", 5.0, 1.0, 0.0, -0.5, -0.5, True, False),
        4: SystemNode(4, "Target", "Test", 10.0, 0.0, 0.0, -0.5, -0.5, True, True),
    }
    g = JumpGraph(max_precompute_ly=8.0)
    g.build_from_nodes(nodes)

    # Without ignore list, BadMid wins (station + shorter)
    cm, nh = g.reverse_dijkstra(4, 7.0, prefer_stations=True, avoid_incursions=False, ignored_systems=set())
    r1 = g.reconstruct_route(1, 4, cm, nh, 3000.0, 5)
    assert [h["name"] for h in r1["hops"]] == ["Origin", "BadMid", "Target"]

    # With BadMid ignored, routes via SafeMid instead
    cm2, nh2 = g.reverse_dijkstra(4, 7.0, prefer_stations=True, avoid_incursions=False, ignored_systems={2})
    r2 = g.reconstruct_route(1, 4, cm2, nh2, 3000.0, 5, ignored_systems={2})
    assert [h["name"] for h in r2["hops"]] == ["Origin", "SafeMid", "Target"]

    # Even if Origin is ignored, can still jump OUT of it and flags origin hop as ignored
    cm3, nh3 = g.reverse_dijkstra(4, 7.0, prefer_stations=True, avoid_incursions=False, ignored_systems={1})
    r3 = g.reconstruct_route(1, 4, cm3, nh3, 3000.0, 5, ignored_systems={1})
    assert [h["name"] for h in r3["hops"]] == ["Origin", "BadMid", "Target"]
    assert r3["hops"][0]["ignored"] is True
    assert r3["hops"][1]["ignored"] is False


def test_refresh_logs_and_sov_labels(tmp_path, monkeypatch):
    from app import db, sov

    test_db = tmp_path / "admin.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()

    log_id = db.insert_refresh_log(
        started_at="2026-12-22T18:00:00+00:00",
        finished_at="2026-12-22T18:00:05+00:00",
        duration_ms=5000,
        trigger_type="sync",
        status="ok",
        stage="idle",
        contracts_count=723,
        sov_systems_count=2710,
    )
    assert log_id > 0
    logs = db.get_refresh_logs(limit=10)
    assert len(logs) == 1
    assert logs[0]["contracts_count"] == 723
    assert logs[0]["status"] == "ok"

    # Sov labels: uncached -> Alliance #<id>; cached -> Name <tag>
    with db.get_conn() as conn:
        conn.execute("INSERT INTO system_sov (system_id, alliance_id, corporation_id, faction_id) VALUES (30000208, 99003581, NULL, NULL)")
        conn.execute("INSERT INTO system_sov (system_id, alliance_id, corporation_id, faction_id) VALUES (30000209, 1354830081, NULL, NULL)")

    labels_before = sov.load_sov_labels()
    assert labels_before[30000208] == "Alliance #99003581"
    assert labels_before[30000209] == "Alliance #1354830081"

    sov.upsert_alliance(1354830081, "Goonswarm Federation", "CONDI")
    labels_after = sov.load_sov_labels()
    assert labels_after[30000209] == "Goonswarm Federation <CONDI>"
    assert labels_after[30000208] == "Alliance #99003581"


def test_warned_systems_keep_route_and_flag_hops():
    nodes = {
        1: SystemNode(1, "Origin", "Test", 0.0, 0.0, 0.0, -0.5, -0.5, True, True),
        2: SystemNode(2, "WarnMid", "Test", 5.0, 0.0, 0.0, -0.5, -0.5, True, True),
        3: SystemNode(3, "AltMid", "Test", 5.0, 1.0, 0.0, -0.5, -0.5, True, False),
        4: SystemNode(4, "Target", "Test", 10.0, 0.0, 0.0, -0.5, -0.5, True, True),
    }
    g = JumpGraph(max_precompute_ly=8.0)
    g.build_from_nodes(nodes)

    # WarnMid is warned (NOT ignored) -> still routed through, flagged as warned
    cm, nh = g.reverse_dijkstra(4, 7.0, prefer_stations=True, avoid_incursions=False, ignored_systems=set())
    r = g.reconstruct_route(1, 4, cm, nh, 3000.0, 5, warned_systems={2: "Gate camp"})
    assert [h["name"] for h in r["hops"]] == ["Origin", "WarnMid", "Target"]
    assert r["has_warned_hop"] is True
    assert r["warned_hops"] == [{"name": "WarnMid", "note": "Gate camp"}]
    assert r["hops"][1]["warned"] is True
    assert r["hops"][1]["warn_note"] == "Gate camp"
    assert r["hops"][0]["warned"] is False


def test_ignored_mode_migration_and_filter_dimensions_persistence(tmp_path, monkeypatch):
    from app import db

    test_db = tmp_path / "mig.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    # Simulate legacy ignored_systems table missing `mode` column
    with db.get_conn() as conn:
        conn.execute("CREATE TABLE ignored_systems (system_id INTEGER PRIMARY KEY, note TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL)")
        conn.execute("INSERT INTO ignored_systems VALUES (30002537, 'old camp', '2026-12-22T00:00:00+00:00')")
    db.init_db()
    with db.get_conn() as conn:
        row = conn.execute("SELECT mode FROM ignored_systems WHERE system_id=30002537").fetchone()
        assert row["mode"] == "ignore"

    saved = db.save_settings({
        "ship_filter_classes": ["Dread"],
        "ship_filter_categories": ["T1", "Navy"],
        "ship_filter_factions": ["Minmatar"],
    })
    assert saved["ship_filter_classes"] == ["Dread"]
    assert saved["ship_filter_categories"] == ["T1", "Navy"]
    assert saved["ship_filter_factions"] == ["Minmatar"]


def test_implied_hull_pricing_and_outliers():
    # 5 NFI contracts at 4.0-4.5B with 300M extras -> implied 3.7B..4.2B (avg 3.95B)
    # Plus 1 troll contract at 500B and 1 negative implied contract
    samples = [
        {"implied_hull_price": 3.7e9},
        {"implied_hull_price": 3.8e9},
        {"implied_hull_price": 3.95e9},
        {"implied_hull_price": 4.1e9},
        {"implied_hull_price": 4.2e9},
        {"implied_hull_price": 500.0e9},  # outlier above 3x median
        {"implied_hull_price": -100.0e6}, # non-positive outlier
    ]
    stats, annotated = compute_hull_stats_from_samples(samples)
    assert stats["sample_count"] == 5
    assert stats["outlier_count"] == 2
    assert math.isclose(stats["avg_hull_price"], 3.95e9)
    assert math.isclose(stats["median_hull_price"], 3.95e9)
    assert math.isclose(stats["min_hull_price"], 3.7e9)
    assert math.isclose(stats["max_hull_price"], 4.2e9)
    outlier_flags = [s["is_outlier"] for s in annotated]
    assert outlier_flags == [False, False, False, False, False, True, True]


def test_everef_check_update_ignores_empty_outage_archive(monkeypatch):
    from unittest.mock import MagicMock
    from app.sources import everef

    def make_client(content_length: str, remote_millis: str):
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.headers = {
            "x-bz-info-src_last_modified_millis": remote_millis,
            "content-length": content_length,
        }
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.head.return_value = resp
        return client

    src = everef.EveRefContractSource("https://example.invalid/latest.tar.bz2")

    # Small outage archive (< 10 KB) -> remote_empty=True, update_available=False even if version differs
    monkeypatch.setattr(everef.httpx, "Client", lambda **_kw: make_client("349", "2000000"))
    res_empty = src.check_update("1000000")
    assert res_empty.remote_empty is True
    assert res_empty.update_available is False
    assert res_empty.content_length == 349

    # Normal archive (~6 MB) with newer version -> remote_empty=False, update_available=True
    monkeypatch.setattr(everef.httpx, "Client", lambda **_kw: make_client("6000000", "2000000"))
    res_ok = src.check_update("1000000")
    assert res_ok.remote_empty is False
    assert res_ok.update_available is True
    assert res_ok.content_length == 6000000

    # Normal archive with same version -> remote_empty=False, update_available=False
    monkeypatch.setattr(everef.httpx, "Client", lambda **_kw: make_client("6000000", "2000000"))
    res_same = src.check_update("2000000")
    assert res_same.remote_empty is False
    assert res_same.update_available is False


def test_zero_idle_uvicorn_server_exits_on_signal():
    import asyncio
    import signal
    import uvicorn
    from app.server import ZeroIdleUvicornServer

    async def _run():
        cfg = uvicorn.Config("app.main:app", date_header=False)
        srv = ZeroIdleUvicornServer(cfg)
        task = asyncio.create_task(srv.main_loop())
        await asyncio.sleep(0.05)
        assert not task.done()
        srv.handle_exit(signal.SIGTERM, None)
        await asyncio.wait_for(task, timeout=1.0)
        assert srv.should_exit is True

    asyncio.run(_run())


def test_janice_3day_cache_and_force_override(tmp_path, monkeypatch):
    import datetime as dt
    from unittest.mock import MagicMock
    from app import db, janice

    test_db = tmp_path / "jcache.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()
    monkeypatch.setattr(janice, "JANICE_API_KEY", "test-key")
    monkeypatch.setattr(janice, "ISOTOPE_TYPE_IDS", set())

    now = dt.datetime.now(dt.timezone.utc)
    fresh_ts = (now - dt.timedelta(days=1)).isoformat()
    stale_ts = (now - dt.timedelta(days=4)).isoformat()

    with db.get_conn() as conn:
        conn.executemany(
            "INSERT INTO inv_types (type_id, group_id, name, published, volume) VALUES (?, 1, ?, 1, 1.0)",
            [(1, "FreshItem"), (2, "StaleItem"), (3, "NewItem")],
        )
        conn.executemany(
            "INSERT INTO janice_prices (type_id, sell_price, buy_price, split_price, updated_at) VALUES (?, ?, 0, 0, ?)",
            [(1, 111.0, fresh_ts), (2, 222.0, stale_ts)],
        )

    posted_payloads: list[str] = []

    def fake_client(**_kw):
        c = MagicMock()
        c.__enter__.return_value = c
        c.__exit__.return_value = False

        def fake_post(_url, headers=None, content=b""):
            text = content.decode("utf-8")
            posted_payloads.append(text)
            names = [line for line in text.splitlines() if line]
            name_map = {"FreshItem": (1, 999.0), "StaleItem": (2, 250.0), "NewItem": (3, 350.0)}
            resp = MagicMock()
            resp.raise_for_status = MagicMock()
            resp.json.return_value = [
                {"itemType": {"eid": name_map[n][0]}, "immediatePrices": {"sellPrice": name_map[n][1], "buyPrice": 0.0, "splitPrice": 0.0}}
                for n in names
            ]
            return resp

        c.post.side_effect = fake_post
        return c

    monkeypatch.setattr(janice.httpx, "Client", fake_client)

    # First call: only StaleItem + NewItem queried; FreshItem reused from cache
    r1 = janice.fetch_janice_prices({1, 2, 3}, force=False, ttl_days=3)
    assert r1 == {"fetched": 2, "priced": 2, "cached": 1, "total_requested": 3, "api_calls": 1}
    assert posted_payloads == ["NewItem\nStaleItem"]

    # Second call immediately: pure cache hit (0 API calls)
    r2 = janice.fetch_janice_prices({1, 2, 3}, force=False, ttl_days=3)
    assert r2 == {"fetched": 0, "priced": 0, "cached": 3, "total_requested": 3, "api_calls": 0}
    assert len(posted_payloads) == 1

    # Force call: bypasses cache and re-fetches all 3 items
    r3 = janice.fetch_janice_prices({1, 2, 3}, force=True, ttl_days=3)
    assert r3 == {"fetched": 3, "priced": 3, "cached": 0, "total_requested": 3, "api_calls": 1}
    assert posted_payloads[-1] == "FreshItem\nNewItem\nStaleItem"
    assert janice.load_janice_sell_prices()[1] == 999.0


def test_everef_conditional_head_and_incremental_diffs(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from app import db, incursions, sov, structures

    test_db = tmp_path / "diffs.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()

    state = {
        "ver": "100",
        "structs": {"1": {"solar_system_id": 30001, "region_id": 10001, "name": "KeepA", "is_public_structure": True},
                    "2": {"solar_system_id": 30002, "region_id": 10001, "name": "FortB", "is_public_structure": True}},
        "incs": [{"infested_solar_systems": [30001, 30002]}],
        "sov": [{"system_id": 30001, "alliance_id": 10, "corporation_id": None, "faction_id": None},
                {"system_id": 30002, "alliance_id": 20, "corporation_id": None, "faction_id": None}],
    }
    get_calls = {"structs": 0, "incs": 0, "sov": 0}

    def fake_client(**_kw):
        c = MagicMock()
        c.__enter__.return_value = c
        c.__exit__.return_value = False

        def fake_head(url):
            r = MagicMock()
            r.status_code = 200
            r.raise_for_status = MagicMock()
            r.headers = {"x-bz-info-src_last_modified_millis": state["ver"]}
            return r

        def fake_get(url):
            import json as _json
            r = MagicMock()
            r.status_code = 200
            r.raise_for_status = MagicMock()
            r.headers = {"x-bz-info-src_last_modified_millis": state["ver"]}
            if "structures" in url:
                get_calls["structs"] += 1
                r.content = _json.dumps(state["structs"]).encode("utf-8")
            elif "incursions" in url:
                get_calls["incs"] += 1
                r.json.return_value = state["incs"]
            else:
                get_calls["sov"] += 1
                r.content = _json.dumps(state["sov"]).encode("utf-8")
            return r

        c.head.side_effect = fake_head
        c.get.side_effect = fake_get
        return c

    monkeypatch.setattr(structures.httpx, "Client", fake_client)
    monkeypatch.setattr(incursions.httpx, "Client", fake_client)
    monkeypatch.setattr(sov.httpx, "Client", fake_client)

    # Pass 1: initial populate (all GET)
    _, si1 = structures.fetch_and_save_structures()
    inc1, ii1 = incursions.fetch_and_save_incursions()
    sv1 = sov.fetch_and_save_sov()
    assert si1["added"] == 2 and si1["skipped"] is False
    assert inc1 == {30001, 30002} and ii1["added"] == 2
    assert sv1["added"] == 2 and sv1["skipped"] is False

    # Pass 2: unchanged remote version -> all skipped (no extra GET calls)
    _, si2 = structures.fetch_and_save_structures()
    _, ii2 = incursions.fetch_and_save_incursions()
    sv2 = sov.fetch_and_save_sov()
    assert si2["skipped"] is True and ii2["skipped"] is True and sv2["skipped"] is True
    assert get_calls == {"structs": 1, "incs": 1, "sov": 1}

    # Pass 3: remote version advances with partial changes (1 updated, 1 removed, 1 added)
    state["ver"] = "200"
    state["structs"] = {
        "1": {"solar_system_id": 30001, "region_id": 10001, "name": "KeepA-Renamed", "is_public_structure": True},
        "3": {"solar_system_id": 30003, "region_id": 10001, "name": "AstraC", "is_public_structure": True},
    }
    state["incs"] = [{"infested_solar_systems": [30002, 30003]}]
    state["sov"] = [
        {"system_id": 30001, "alliance_id": 99, "corporation_id": None, "faction_id": None},
        {"system_id": 30003, "alliance_id": 30, "corporation_id": None, "faction_id": None},
    ]
    sm3, si3 = structures.fetch_and_save_structures()
    inc3, ii3 = incursions.fetch_and_save_incursions()
    sv3 = sov.fetch_and_save_sov()
    assert si3["added"] == 1 and si3["updated"] == 1 and si3["removed"] == 1
    assert set(sm3.keys()) == {1, 3} and sm3[1][1] == "KeepA-Renamed"
    assert inc3 == {30002, 30003} and ii3["added"] == 1 and ii3["removed"] == 1
    assert sv3["added"] == 1 and sv3["updated"] == 1 and sv3["removed"] == 1

    # Pass 4: force=True bypasses HEAD check and re-downloads
    _, si4 = structures.fetch_and_save_structures(force=True)
    assert si4["skipped"] is False and si4["changed"] is False
    assert get_calls["structs"] == 3


def test_contracts_incremental_diff_deletes_removed_contracts(tmp_path, monkeypatch):
    from app import db, main

    test_db = tmp_path / "cdiff.db"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    db.init_db()

    def make_c(cid, price):
        return (
            cid, "item_exchange", f"Title {cid}", price, 1000.0,
            "2026-12-20T00:00:00Z", "2026-12-30T00:00:00Z", 10001, 30001,
            60001, 60001, "Station", 1, 0, 0, 0, 19720, 1, 1,
        )

    def make_it(cid, tid, qty=1):
        return (cid, tid, f"Item {tid}", qty, 1, 0, None, None, None, 1 if tid == 19720 else 0)

    # Initial insert: 100 (unchanged), 200 (price updated), 300 (will be removed)
    d1 = main.apply_contracts_diff(
        [make_c(100, 4.0e9), make_c(200, 5.0e9), make_c(300, 6.0e9)],
        [make_it(100, 19720), make_it(200, 19720), make_it(300, 19720)],
    )
    assert d1 == {"added": 3, "updated": 0, "removed": 0, "unchanged": 0, "total": 3}

    # Diff 2: 100 unchanged, 200 price changed + extra item, 300 gone, 400 added
    d2 = main.apply_contracts_diff(
        [make_c(100, 4.0e9), make_c(200, 4.8e9), make_c(400, 7.0e9)],
        [make_it(100, 19720), make_it(200, 19720), make_it(200, 17887, 5000), make_it(400, 19720)],
    )
    assert d2 == {"added": 1, "updated": 1, "removed": 1, "unchanged": 1, "total": 3}

    with db.get_conn() as conn:
        cids = sorted(r["contract_id"] for r in conn.execute("SELECT contract_id FROM contracts").fetchall())
        assert cids == [100, 200, 400]
        gone_items = conn.execute("SELECT COUNT(*) AS c FROM contract_items WHERE contract_id = 300").fetchone()["c"]
        assert gone_items == 0
        p200 = conn.execute("SELECT price FROM contracts WHERE contract_id = 200").fetchone()["price"]
        assert p200 == 4.8e9
        c200_items = conn.execute("SELECT COUNT(*) AS c FROM contract_items WHERE contract_id = 200").fetchone()["c"]
        assert c200_items == 2


def test_everef_single_pass_parse_and_temp_cleanup(tmp_path, monkeypatch):
    import io
    import json as _json
    import tarfile
    from unittest.mock import MagicMock
    from app.sources import everef

    archive_path = tmp_path / "test-contracts.tar.bz2"
    monkeypatch.setattr(everef, "EVEREF_ARCHIVE_PATH", archive_path)

    # Build a synthetic .tar.bz2 archive in memory
    tar_bytes = io.BytesIO()
    files = {
        "meta.json": _json.dumps({"scrape_start": "2026-12-29T10:00:00Z", "scrape_end": "2026-12-29T10:01:00Z"}).encode("utf-8"),
        "contracts.csv": (
            "contract_id,type,title,price,volume,date_issued,date_expired,region_id,system_id,start_location_id,station_id\n"
            "10,item_exchange,Clean dread,4000000000,1000,2026-12-20T00:00:00Z,2026-12-30T00:00:00Z,10001,30001,60001,60001\n"
            "20,item_exchange,Swap + abyssal,5000000000,1000,2026-12-20T00:00:00Z,2026-12-30T00:00:00Z,10001,30001,60001,60001\n"
            "30,auction,Skip auction,1000000000,1000,2026-12-20T00:00:00Z,2026-12-30T00:00:00Z,10001,30001,60001,60001\n"
        ).encode("utf-8"),
        "contract_items.csv": (
            "contract_id,type_id,quantity,is_included,is_blueprint_copy,material_efficiency,time_efficiency,runs\n"
            "10,19720,1,true,false,,,\n"
            "10,17887,10000,true,false,,,\n"
            "20,19720,1,true,false,,,\n"
            "20,44992,1,false,false,,,\n"
            "30,19720,1,true,false,,,\n"
        ).encode("utf-8"),
        "contract_dynamic_items.csv": "contract_id,item_id\n20,99999\n".encode("utf-8"),
    }
    with tarfile.open(fileobj=tar_bytes, mode="w:bz2") as tf:
        for name, data in files.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    payload = tar_bytes.getvalue()

    def fake_client(**_kw):
        c = MagicMock()
        c.__enter__.return_value = c
        c.__exit__.return_value = False
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.headers = {"x-bz-info-src_last_modified_millis": "12345", "content-length": str(len(payload))}
        resp.iter_bytes.return_value = [payload]
        stream_ctx = MagicMock()
        stream_ctx.__enter__.return_value = resp
        stream_ctx.__exit__.return_value = False
        c.stream.return_value = stream_ctx
        return c

    monkeypatch.setattr(everef.httpx, "Client", fake_client)

    src = everef.EveRefContractSource("https://example.invalid/latest.tar.bz2")
    snap = src.fetch_contracts({19720})
    assert snap.total_public_contracts == 3
    assert snap.item_exchange_contracts == 2
    by_id = {rc.contract_id: rc for rc in snap.contracts}
    assert set(by_id.keys()) == {10, 20}
    assert by_id[10].has_requested_items is False and by_id[10].has_abyssal is False
    assert len(by_id[10].items) == 2
    assert by_id[20].has_requested_items is True and by_id[20].has_abyssal is True
    assert not archive_path.exists()
    assert not archive_path.with_suffix(".bz2.tmp").exists()


def test_security_hardening_spa_traversal_eve_icon_and_input_limits():
    import pytest
    from fastapi import HTTPException
    from pydantic import ValidationError
    from app import main

    # Path traversal blocked in SPA fallback
    for bad_path in ("../app/config.py", "../../etc/passwd", "../data/app.db"):
        with pytest.raises(HTTPException) as exc:
            main.spa_fallback(bad_path)
        assert exc.value.status_code == 404

    # Arbitrary icon downloads blocked (only isotope IDs allowed)
    with pytest.raises(HTTPException) as exc:
        main.api_eve_icon(999999)
    assert exc.value.status_code == 404

    # Input length bounds enforced
    with pytest.raises(ValidationError):
        main.IgnoreSystemPayload(system_id=1, note="a" * 301)
    with pytest.raises(ValidationError):
        main.AllianceLabelPayload(alliance_id=1, name="a" * 121)
    with pytest.raises(ValidationError):
        main.SettingsUpdate(search="a" * 201)
