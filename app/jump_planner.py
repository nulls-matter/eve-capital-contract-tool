from __future__ import annotations

import gc
import heapq
import logging
import math
from array import array
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from app.config import DOTLAN_JUMP_BASE, LY_METERS
from app.db import get_conn

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SystemNode:
    system_id: int
    name: str
    region_name: str
    x_ly: float
    y_ly: float
    z_ly: float
    true_sec: float
    sec_display: float
    is_cyno_eligible: bool
    has_npc_station: bool


def calc_max_jump_range(base_range_ly: float, jdc: int) -> float:
    return base_range_ly * (1.0 + 0.20 * jdc)


def calc_effective_fuel_per_ly(
    base_fuel_per_ly: float,
    jfc: int,
    jf: int = 0,
    is_jf: bool = False,
) -> float:
    eff = base_fuel_per_ly * (1.0 - 0.10 * jfc)
    if is_jf:
        eff *= (1.0 - 0.10 * jf)
    return eff


def calc_hop_fuel(
    dist_ly: float,
    base_fuel_per_ly: float,
    jfc: int,
    jf: int = 0,
    is_jf: bool = False,
) -> int:
    return math.ceil(dist_ly * calc_effective_fuel_per_ly(base_fuel_per_ly, jfc, jf=jf, is_jf=is_jf))


def build_dotlan_url(
    ship_name: str,
    jdc: int,
    jfc: int,
    jf: int,
    prefer_stations: bool,
    origin_name: str,
    target_name: str,
) -> str:
    ship_slug = ship_name.replace(" ", "_")
    skills = f"{jdc}{jfc}{jf}"
    if prefer_stations:
        return f"{DOTLAN_JUMP_BASE}/{ship_slug},{skills},S/{origin_name}:{target_name}"
    return f"{DOTLAN_JUMP_BASE}/{ship_slug},{skills}/{origin_name}:{target_name}"


class JumpGraph:
    """In-memory k-space jump graph stored in compact CSR stdlib arrays (~12x less RAM than Python tuples)."""

    def __init__(self, max_precompute_ly: float = 10.1) -> None:
        self.max_precompute_ly = max_precompute_ly
        self.systems: dict[int, SystemNode] = {}
        self._id_to_idx: dict[int, int] = {}
        self._offsets: array = array("I")
        self._nbr_ids: array = array("I")
        self._nbr_dists: array = array("d")
        self._built = False

    def load_from_db(self) -> None:
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT s.system_id, s.name, r.region_name,
                       s.x, s.y, s.z, s.true_sec, s.sec_display,
                       s.is_cyno_eligible, s.has_npc_station
                FROM systems s
                JOIN regions r ON r.region_id = s.region_id
                WHERE s.is_kspace = 1
                """
            ).fetchall()

        nodes: dict[int, SystemNode] = {}
        for r in rows:
            nodes[int(r["system_id"])] = SystemNode(
                system_id=int(r["system_id"]),
                name=r["name"],
                region_name=r["region_name"],
                x_ly=float(r["x"]) / LY_METERS,
                y_ly=float(r["y"]) / LY_METERS,
                z_ly=float(r["z"]) / LY_METERS,
                true_sec=float(r["true_sec"]),
                sec_display=float(r["sec_display"]),
                is_cyno_eligible=bool(r["is_cyno_eligible"]),
                has_npc_station=bool(r["has_npc_station"]),
            )
        self.build_from_nodes(nodes)

    def build_from_nodes(self, nodes: dict[int, SystemNode]) -> None:
        self.systems = nodes
        sorted_ids = sorted(nodes.keys())
        id_to_idx = {sid: idx for idx, sid in enumerate(sorted_ids)}
        n_nodes = len(sorted_ids)

        cell_size = self.max_precompute_ly
        grid: dict[tuple[int, int, int], list[SystemNode]] = defaultdict(list)

        for n in nodes.values():
            cx = math.floor(n.x_ly / cell_size)
            cy = math.floor(n.y_ly / cell_size)
            cz = math.floor(n.z_ly / cell_size)
            grid[(cx, cy, cz)].append(n)

        max_sq = self.max_precompute_ly * self.max_precompute_ly
        tmp_ids: list[array] = [array("I") for _ in range(n_nodes)]
        tmp_dists: list[array] = [array("d") for _ in range(n_nodes)]

        neighbor_offsets = [
            (dx, dy, dz)
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for dz in (-1, 0, 1)
        ]

        for (cx, cy, cz), cell_nodes in grid.items():
            for n1 in cell_nodes:
                x1, y1, z1 = n1.x_ly, n1.y_ly, n1.z_ly
                s1 = n1.system_id
                i1 = id_to_idx[s1]
                ids1 = tmp_ids[i1]
                dists1 = tmp_dists[i1]
                for dx, dy, dz in neighbor_offsets:
                    other_nodes = grid.get((cx + dx, cy + dy, cz + dz))
                    if not other_nodes:
                        continue
                    for n2 in other_nodes:
                        s2 = n2.system_id
                        if s2 <= s1:
                            continue
                        ddx = x1 - n2.x_ly
                        ddy = y1 - n2.y_ly
                        ddz = z1 - n2.z_ly
                        dsq = ddx * ddx + ddy * ddy + ddz * ddz
                        if dsq <= max_sq:
                            d = math.sqrt(dsq)
                            ids1.append(s2)
                            dists1.append(d)
                            i2 = id_to_idx[s2]
                            tmp_ids[i2].append(s1)
                            tmp_dists[i2].append(d)

        offsets = array("I", [0])
        nbr_ids = array("I")
        nbr_dists = array("d")
        running = 0
        for idx in range(n_nodes):
            lst_i = tmp_ids[idx]
            lst_d = tmp_dists[idx]
            nbr_ids.extend(lst_i)
            nbr_dists.extend(lst_d)
            running += len(lst_i)
            offsets.append(running)

        tmp_ids.clear()
        tmp_dists.clear()
        grid.clear()

        self._id_to_idx = id_to_idx
        self._offsets = offsets
        self._nbr_ids = nbr_ids
        self._nbr_dists = nbr_dists
        self._built = True
        edge_count = running // 2
        gc.collect()
        logger.info("Jump graph built (CSR): %d k-space systems, %d edges (<= %.1f LY)", n_nodes, edge_count, self.max_precompute_ly)

    def is_built(self) -> bool:
        return self._built and len(self.systems) > 0

    def reverse_dijkstra(
        self,
        target_system_id: int,
        max_range_ly: float,
        prefer_stations: bool = True,
        avoid_incursions: bool = True,
        incursion_systems: set[int] | None = None,
        ignored_systems: set[int] | None = None,
    ) -> tuple[dict[int, tuple[int, int, float]], dict[int, tuple[int, float]]]:
        """Compute optimal cyno routes from all reachable systems TO target_system_id.

        Optimizes lexicographically:
          1. Fewest jumps
          2. Fewest non-station midpoints (when prefer_stations=True)
          3. Shortest total light-years

        Neither origin nor target is penalized as a midpoint.
        Returns (cost_map, next_hop_map) where next_hop_map[u] = (v, edge_dist_ly).
        """
        incursions = incursion_systems or set()
        ignored = ignored_systems or set()
        blocked_midpoints = (incursions if avoid_incursions else set()) | ignored

        target = self.systems.get(target_system_id)
        if target is None or not target.is_cyno_eligible:
            return {}, {}

        use_range = max_range_ly
        cost_map: dict[int, tuple[int, int, float]] = {target_system_id: (0, 0, 0.0)}
        next_hop: dict[int, tuple[int, float]] = {}
        heap: list[tuple[int, int, float, int]] = [(0, 0, 0.0, target_system_id)]

        id_to_idx = self._id_to_idx
        offsets = self._offsets
        nbr_ids = self._nbr_ids
        nbr_dists = self._nbr_dists
        systems = self.systems

        while heap:
            jumps, non_sta, total_ly, v_id = heapq.heappop(heap)
            best = cost_map.get(v_id)
            if best is None or (jumps, non_sta, total_ly) > best:
                continue

            v_node = systems[v_id]
            if v_id != target_system_id:
                if not v_node.is_cyno_eligible:
                    continue
                if v_id in blocked_midpoints:
                    continue

            mid_penalty = 0 if (not prefer_stations or v_id == target_system_id or v_node.has_npc_station) else 1

            v_idx = id_to_idx.get(v_id)
            if v_idx is None:
                continue
            start = offsets[v_idx]
            end = offsets[v_idx + 1]

            for ei in range(start, end):
                dist_ly = nbr_dists[ei]
                if dist_ly > use_range:
                    continue
                u_id = nbr_ids[ei]
                new_cost = (jumps + 1, non_sta + mid_penalty, total_ly + dist_ly)
                prev = cost_map.get(u_id)
                if prev is None or new_cost < prev:
                    cost_map[u_id] = new_cost
                    next_hop[u_id] = (v_id, dist_ly)
                    u_node = systems[u_id]
                    if u_node.is_cyno_eligible and u_id not in blocked_midpoints:
                        heapq.heappush(heap, (new_cost[0], new_cost[1], new_cost[2], u_id))

        return cost_map, next_hop

    def reconstruct_route(
        self,
        origin_system_id: int,
        target_system_id: int,
        cost_map: dict[int, tuple[int, int, float]],
        next_hop: dict[int, tuple[int, float]],
        base_fuel_per_ly: float,
        jfc: int,
        incursion_systems: set[int] | None = None,
        jf: int = 0,
        is_jf: bool = False,
        ignored_systems: set[int] | None = None,
        warned_systems: dict[int, str] | None = None,
        sov_labels: dict[int, str] | None = None,
    ) -> dict[str, Any] | None:
        incursions = incursion_systems or set()
        ignored = ignored_systems or set()
        warned = warned_systems or {}
        sovs = sov_labels or {}
        if origin_system_id == target_system_id:
            node = self.systems.get(origin_system_id)
            if node is None:
                return None
            hop = {
                "system_id": node.system_id,
                "name": node.name,
                "region_name": node.region_name,
                "sec_display": node.sec_display,
                "has_npc_station": node.has_npc_station,
                "incursion": node.system_id in incursions,
                "ignored": node.system_id in ignored,
                "warned": node.system_id in warned,
                "warn_note": warned.get(node.system_id, ""),
                "sov_owner": sovs.get(node.system_id) if node.sec_display <= 0.0 else None,
                "leg_ly": 0.0,
                "leg_fuel": 0,
            }
            return {
                "reachable": True,
                "jumps": 0,
                "non_station_midpoints": 0,
                "total_ly": 0.0,
                "fuel_units": 0,
                "has_warned_hop": hop["warned"],
                "warned_hops": [{"name": hop["name"], "note": hop["warn_note"]}] if hop["warned"] else [],
                "hops": [hop],
            }

        cost = cost_map.get(origin_system_id)
        if cost is None:
            return None

        hops: list[dict[str, Any]] = []
        cur = origin_system_id
        total_fuel = 0
        total_ly = 0.0
        cur_node = self.systems[cur]
        hops.append(
            {
                "system_id": cur_node.system_id,
                "name": cur_node.name,
                "region_name": cur_node.region_name,
                "sec_display": cur_node.sec_display,
                "has_npc_station": cur_node.has_npc_station,
                "incursion": cur_node.system_id in incursions,
                "ignored": cur_node.system_id in ignored,
                "warned": cur_node.system_id in warned,
                "warn_note": warned.get(cur_node.system_id, ""),
                "sov_owner": sovs.get(cur_node.system_id) if cur_node.sec_display <= 0.0 else None,
                "leg_ly": 0.0,
                "leg_fuel": 0,
            }
        )

        guard = 0
        while cur != target_system_id and guard < 200:
            step = next_hop.get(cur)
            if step is None:
                return None
            nxt, leg_ly = step
            leg_fuel = calc_hop_fuel(leg_ly, base_fuel_per_ly, jfc, jf=jf, is_jf=is_jf)
            total_fuel += leg_fuel
            total_ly += leg_ly
            nxt_node = self.systems[nxt]
            hops.append(
                {
                    "system_id": nxt_node.system_id,
                    "name": nxt_node.name,
                    "region_name": nxt_node.region_name,
                    "sec_display": nxt_node.sec_display,
                    "has_npc_station": nxt_node.has_npc_station,
                    "incursion": nxt_node.system_id in incursions,
                    "ignored": nxt_node.system_id in ignored,
                    "warned": nxt_node.system_id in warned,
                    "warn_note": warned.get(nxt_node.system_id, ""),
                    "sov_owner": sovs.get(nxt_node.system_id) if nxt_node.sec_display <= 0.0 else None,
                    "leg_ly": round(leg_ly, 3),
                    "leg_fuel": leg_fuel,
                }
            )
            cur = nxt
            guard += 1

        warned_hops = [{"name": h["name"], "note": h["warn_note"]} for h in hops if h["warned"]]
        return {
            "reachable": True,
            "jumps": cost[0],
            "non_station_midpoints": cost[1],
            "total_ly": round(total_ly, 3),
            "fuel_units": total_fuel,
            "has_warned_hop": len(warned_hops) > 0,
            "warned_hops": warned_hops,
            "hops": hops,
        }


jump_graph = JumpGraph()
