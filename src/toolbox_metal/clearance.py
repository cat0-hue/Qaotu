"""网表几何的最小间隙（µm），供 export_ir.minimum_clearance_um 调用。

度量定义（「双法向」间隙）：
  在同一组环（ring）里，取两条**不相邻**、方向**近似反平行**（夹角 ≤ 15°）、
  且互相投影有重叠的线段，二者的最短距离即一个「对边间隙」——
  既覆盖缝宽（地与金属之间的空隙），也覆盖线宽（金属条两侧）。
  最小间隙 = 所有这类对边距离的最小值（只在 SEARCH_UM 内搜索，没有更近的就报 SEARCH_UM）。
  这样不会把弧离散化后的相邻顶点（≈0.1 µm）或尖角两条边误判成缝，
  shapely 的 minimum_clearance 只看顶点间距，不适用。

阶段：
  after_hygiene  — 每张构造片（卫生/坍缩后）单独测。
  before_fillet  — 每个芯片：ground_plan − ∪etch ∪ 金属，布尔后整体测。
  after_fillet   — 倒角在 AEDT 里做，离线没有几何：抛 NotImplementedError，
                   请在建模机上用 render_netlist 后核。

本模块不能被 exporters/netlist.py 导入（导出路径不得含建模补丁）。
"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path

ANTIPARALLEL_DEG = 15.0
SEARCH_UM = 20.0
_BH = None


def _bh():
    global _BH
    if _BH is None:
        p = Path(__file__).resolve().parents[1] / "out" / "build_hfss.py"
        spec = importlib.util.spec_from_file_location("_qaotu_build_hfss_clearance", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _BH = mod
    return _BH


def _segments(rings):
    out = []
    for rid, ring in enumerate(rings):
        pts = [tuple(map(float, p)) for p in ring]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        n = len(pts)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            if a != b:
                out.append((rid, i, n, a, b))
    return out


def ring_set_clearance(rings, search_um: float = SEARCH_UM) -> float:
    """一组环的双法向最小间隙。"""
    from shapely import STRtree
    from shapely.geometry import LineString
    segs = _segments(rings)
    if not segs:
        return search_um
    lines = [LineString([s[3], s[4]]) for s in segs]
    tree = STRtree(lines)
    cos_t = math.cos(math.radians(ANTIPARALLEL_DEG))
    best = search_um
    li, ri = tree.query(lines, predicate="dwithin", distance=search_um)
    for i, j in zip(li.tolist(), ri.tolist()):
        if j <= i:
            continue
        r1, k1, n1, a1, b1 = segs[i]
        r2, k2, n2, a2, b2 = segs[j]
        if r1 == r2 and ((k1 - k2) % n1 in (1, n1 - 1)):
            continue  # 相邻边
        d1 = (b1[0] - a1[0], b1[1] - a1[1]); l1 = math.hypot(*d1)
        d2 = (b2[0] - a2[0], b2[1] - a2[1]); l2 = math.hypot(*d2)
        if (d1[0] * d2[0] + d1[1] * d2[1]) / (l1 * l2) > -cos_t:
            continue  # 不反平行
        u = (d1[0] / l1, d1[1] / l1)
        t1 = (a2[0] - a1[0]) * u[0] + (a2[1] - a1[1]) * u[1]
        t2 = (b2[0] - a1[0]) * u[0] + (b2[1] - a1[1]) * u[1]
        if max(t1, t2) <= 1e-9 or min(t1, t2) >= l1 - 1e-9:
            continue  # 投影不重叠
        d = lines[i].distance(lines[j])
        if d < best:
            best = d
    return best


def _poly_rings(geom):
    gs = getattr(geom, "geoms", [geom])
    rings = []
    for g in gs:
        if g.is_empty or g.geom_type != "Polygon":
            continue
        rings.append(list(g.exterior.coords))
        rings.extend(list(r.coords) for r in g.interiors)
    return rings


def minimum_clearance_um(netlist: dict, stage: str = "after_hygiene") -> float:
    bh = _bh()
    sheets = bh.construct_sheets(netlist)
    if stage == "after_hygiene":
        return min((ring_set_clearance(bh.sheet_global_rings(s)) for s in sheets),
                   default=SEARCH_UM)
    if stage == "before_fillet":
        from shapely.geometry import Polygon, box
        from shapely.ops import unary_union
        best = SEARCH_UM
        chips = netlist.get("chips") or {}
        for chip, info in chips.items():
            gp = info.get("ground_plan_um")
            if not gp:
                continue
            mine = [s for s in sheets if s["chip"] == chip]
            def P(s):
                r = bh.sheet_global_rings(s)
                return Polygon(r[0], r[1:])
            etch = unary_union([P(s) for s in mine if s["subtract"]])
            metal = unary_union([P(s) for s in mine if not s["subtract"]])
            g = box(*map(float, gp)).difference(etch).union(metal)
            best = min(best, ring_set_clearance(_poly_rings(g)))
        return best
    if stage == "after_fillet":
        raise NotImplementedError(
            "倒角在 AEDT 中完成，after_fillet 间隙只能在建模机上 render_netlist 后核。")
    raise ValueError(f"未知 stage: {stage!r}")
