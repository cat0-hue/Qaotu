# -*- coding: utf-8 -*-
r"""export_geometry.py —— 把 QM 设计导出成「纯几何 JSON」，供无 QM 的机器建模。

为什么这么做
------------
目标机器只连内网、装不上 qiskit_metal，但它有 AEDT + pyaedt。
所以把 **需要 QM 的部分**（读表、buffer 出带状金属、算地平面范围、算引脚端口）
全部放在本机做完，导出成一份自包含的 JSON；对方机器只需要 pyaedt + 这个文件。

导出内容（全部单位 µm，坐标已换算）
----------------------------------
* ``chips``   ：每片芯片的 z、地平面范围、基底盒
* ``objects`` ：每张 sheet 的**外轮廓 + 内孔**（path 行已 buffer 成多边形），带 subtract/layer
* ``ports``   ：端口 sheet 的四个角 + 积分线端点 + 阻抗
* ``meta``    ：来源、单位、生成时间

用法
----
作为库使用::

    from Qaotu.src.exporters.export_geometry import export
    data = export(design)

端口不在这里生成：由 ``src/exporters/export_ir.py`` 按 spec 的
``PORT_PINS`` 调 ``qm_tables.pin_port_quad`` 建。
"""

from __future__ import annotations

import datetime as _dt
import math

import numpy as np

from ..toolbox_python.constants import FLIP_CHIP, MATERIAL
from ..toolbox_metal.qm_tables import chip_extent_um, chip_z_um, iterate_rows

# 设计上**故意**短接到地平面的组件（λ/4 谐振器的近端）。导出时打 unite_with 标记，
# 让 HFSS 那边把它们并与地平面合成一个导体——几何上"贴着"不等于电气上短接。
SHORTED_COMPONENTS = ("resonator", "res")
# 不参与 unite 的组件：Cbit 与谐振器有 200 µm² 重叠，但它是比特的耦合盘，
# 不该因为"和短接的谐振器相连"就被并进地平面。要不要并，等用户决定。
NO_UNITE_COMPONENTS = ()   # 空：Cbit 与谐振器 200 µm² 重叠，跟着一起 unite
CONTACT_TOL_UM = 0.5      # 公共边界短于这个就当没接触
ETCH_FILLET_UM = 2.5     # 缝倒角半径 = 缝宽/2（上限），逐顶点圆弧；AEDT 的 fillet 在 5µm 缝上必失败
SIMPLIFY_UM = 0.10        # 化简容差：0.1 µm（顶点从 7.5k 降到 ~0.9k，面积误差<30µm²）
                          # 0.2 µm 会让 trace_res/etch_C 变形，不能再放大
                          # 目的：把 2000 点的 buffer 多边形压到几百点，Parasolid 才吃得下



def round_corners(geom, radius_um: float, n_seg: int = 6):
    """**逐顶点圆弧**倒角（外环 + 内孔都做）。

    与 buffer 开/闭的区别：不改边长、不缩不涨，只在顶点处用半径 r 的圆弧替换；
    邻边太短时自动把该角的半径压到 0.45×半边长。
    """
    from math import acos, degrees, radians, tan, sin, cos, atan2, hypot
    from shapely.geometry import Polygon as _P

    def _signed_area(pts):
        a = 0.0
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            a += x1 * y2 - x2 * y1
        return 0.5 * a

    def rnd_ring(coords):
        pts = list(coords)
        if pts and pts[0] == pts[-1]:
            pts = pts[:-1]
        # 内孔是顺时针：先反转成逆时针再倒角，最后翻回去，
        # 否则圆弧方向反了会导致环自交、面积暴增。
        cw = _signed_area(pts) < 0
        if cw:
            pts = list(reversed(pts))
        n = len(pts)
        out = []
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            v1 = (a[0] - b[0], a[1] - b[1])
            v2 = (c[0] - b[0], c[1] - b[1])
            l1, l2 = hypot(*v1), hypot(*v2)
            if l1 < 1e-9 or l2 < 1e-9:
                out.append(b)
                continue
            cs = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
            ang = degrees(acos(cs))
            if ang > 175:
                out.append(b)
                continue
            # 退化保护：邻边短于 3r 的顶点本来就落在圆弧上，再倒一次会自交
            if min(l1, l2) < 3.0 * radius_um:
                out.append(b)
                continue
            t = min(radius_um / tan(radians(ang / 2)), 0.45 * l1, 0.45 * l2)
            r_eff = t * tan(radians(ang / 2))
            p1 = (b[0] + v1[0] / l1 * t, b[1] + v1[1] / l1 * t)
            p2 = (b[0] + v2[0] / l2 * t, b[1] + v2[1] / l2 * t)
            bis = ((v1[0] / l1 + v2[0] / l2), (v1[1] / l1 + v2[1] / l2))
            bl = hypot(*bis) or 1.0
            d = r_eff / sin(radians(ang / 2))
            cen = (b[0] + bis[0] / bl * d, b[1] + bis[1] / bl * d)
            a1 = atan2(p1[1] - cen[1], p1[0] - cen[0])
            a2 = atan2(p2[1] - cen[1], p2[0] - cen[0])
            da = a2 - a1
            while da > 3.141592653589793:
                da -= 6.283185307179586
            while da < -3.141592653589793:
                da += 6.283185307179586
            for k in range(n_seg + 1):
                aa = a1 + da * k / n_seg
                out.append((cen[0] + r_eff * cos(aa), cen[1] + r_eff * sin(aa)))
        if cw:
            out = list(reversed(out))
        out.append(out[0])
        return out

    if geom.geom_type != "Polygon":
        return geom
    return _P(rnd_ring(list(geom.exterior.coords)),
              [rnd_ring(list(h.coords)) for h in geom.interiors])




def drop_collinear(ring, tol_um: float = 1e-3):
    """删掉"落在前后两点连线上的中间点"（共线点）。

    shapely 做 union/difference 时会在圆弧与直线的交点处把直边切成很多段，
    这里把共线的中间点合掉，几何**完全不变**（偏差 < tol），但顶点数能降一个量级。
    """
    pts = [list(map(float, p)) for p in ring]
    if len(pts) < 4:
        return pts
    closed = False
    if abs(pts[0][0] - pts[-1][0]) < 1e-12 and abs(pts[0][1] - pts[-1][1]) < 1e-12:
        pts = pts[:-1]
        closed = True
    n = len(pts)
    keep = []
    for i in range(n):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
        ax, ay = b[0] - a[0], b[1] - a[1]
        bx, by = c[0] - b[0], c[1] - b[1]
        la = math.hypot(ax, ay)
        lb = math.hypot(bx, by)
        if la < 1e-12 or lb < 1e-12:
            continue
        # 点到"a→c 直线"的垂距
        cx, cy = c[0] - a[0], c[1] - a[1]
        lc = math.hypot(cx, cy)
        if lc < 1e-12:
            continue
        dist = abs(ax * cy - ay * cx) / lc
        if dist < tol_um:
            continue                      # 共线 → 丢掉
        keep.append(b)
    if len(keep) < 3:
        keep = pts
    if closed:
        keep = keep + [keep[0]]
    return keep



def _snap_ring(ring, tol_um: float = 0.6):
    """合并间距小于 tol 的相邻顶点（清掉 0.3 µm 这类退化边，Parasolid 和倒角都怕它）。"""
    out = []
    for p in ring:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > tol_um:
            out.append([p[0], p[1]])
    if len(out) > 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= tol_um:
        out.pop()
    return out


def fillet_vertices_at(poly, targets, radius_um: float, snap_tol: float = 0.6, n_seg: int = 6):
    """只在**指定坐标**附近倒角（其余顶点不动）。

    :param poly: shapely Polygon（µm）
    :param targets: [(x, y), ...] 要倒角的顶点坐标
    :param radius_um: 目标半径，按相邻边长自动收缩
    :return: (新 Polygon, 实际倒角个数)
    """
    from shapely.geometry import Polygon as _P
    from math import acos, degrees, radians, tan, sin, cos, atan2, hypot

    rings = [_snap_ring(list(poly.exterior.coords)[:-1], snap_tol)]
    for h in poly.interiors:
        rings.append(_snap_ring(list(h.coords)[:-1], snap_tol))

    done = 0
    new_rings = []
    for ri, pts in enumerate(rings):
        n = len(pts)
        out = []
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            near = ri == 0 and any(hypot(b[0] - t[0], b[1] - t[1]) <= snap_tol * 2
                                   for t in targets)
            v1 = (a[0] - b[0], a[1] - b[1])
            v2 = (c[0] - b[0], c[1] - b[1])
            l1, l2 = hypot(*v1), hypot(*v2)
            if (not near) or l1 < 1e-9 or l2 < 1e-9:
                out.append(b)
                continue
            cs = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
            ang = degrees(acos(cs))
            if ang > 175:
                out.append(b)
                continue
            t = min(radius_um / tan(radians(ang / 2)), 0.45 * l1, 0.45 * l2)
            r_eff = t * tan(radians(ang / 2))
            if r_eff < 1e-6:
                out.append(b)
                continue
            p1 = (b[0] + v1[0] / l1 * t, b[1] + v1[1] / l1 * t)
            p2 = (b[0] + v2[0] / l2 * t, b[1] + v2[1] / l2 * t)
            bis = ((v1[0] / l1 + v2[0] / l2), (v1[1] / l1 + v2[1] / l2))
            bl = hypot(*bis) or 1.0
            cen = (b[0] + bis[0] / bl * (r_eff / sin(radians(ang / 2))),
                   b[1] + bis[1] / bl * (r_eff / sin(radians(ang / 2))))
            a1 = atan2(p1[1] - cen[1], p1[0] - cen[0])
            a2 = atan2(p2[1] - cen[1], p2[0] - cen[0])
            da = a2 - a1
            while da > math.pi:
                da -= 2 * math.pi
            while da < -math.pi:
                da += 2 * math.pi
            for k in range(n_seg + 1):
                aa = a1 + da * k / n_seg
                out.append([cen[0] + r_eff * cos(aa), cen[1] + r_eff * sin(aa)])
            done += 1
        new_rings.append(out)
    return _P(new_rings[0], new_rings[1:]), done



def _has_sharp(geom, limit_deg: float = 120.0) -> bool:
    """多边形里是否存在小于 limit_deg 的尖角（含内孔）。"""
    from math import acos, degrees, hypot

    def ring_has(rings):
        for ring in rings:
            pts = list(ring.coords)
            if pts and pts[0] == pts[-1]:
                pts = pts[:-1]
            n = len(pts)
            for i in range(n):
                a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
                v1 = (a[0] - b[0], a[1] - b[1])
                v2 = (c[0] - b[0], c[1] - b[1])
                l1, l2 = hypot(*v1), hypot(*v2)
                if l1 < 1e-9 or l2 < 1e-9:
                    continue
                cs = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
                if degrees(acos(cs)) < limit_deg:
                    return True
        return False

    if geom.geom_type == "Polygon":
        return ring_has([geom.exterior] + list(geom.interiors))
    if geom.geom_type == "MultiPolygon":
        return any(ring_has([g.exterior] + list(g.interiors)) for g in geom.geoms)
    return False



def _circle_fit(ring, tol_um: float = 0.5):
    """环能不能当圆：所有点到质心的距离差 < tol 就返回 (cx, cy, r)，否则 None。"""
    import math
    import numpy as np
    P = np.asarray(ring[:-1] if ring[0] == ring[-1] else ring, dtype=float)
    if len(P) < 8:
        return None
    cx, cy = float(P[:, 0].mean()), float(P[:, 1].mean())
    d = np.hypot(P[:, 0] - cx, P[:, 1] - cy)
    if d.max() - d.min() > tol_um:
        return None
    return (cx, cy, float(d.mean()))


def _annotate_shape(o: dict) -> None:
    """给对象补一个 kind 描述（能在 AEDT 里用解析图元建的，就带上参数）。"""
    rings = o["rings"]
    ext = _circle_fit(rings[0])
    if ext is None:
        return
    cx, cy, r_out = ext
    if len(rings) == 1:
        o["kind"] = "circle"
        o["center"] = [round(cx, 4), round(cy, 4)]
        o["r"] = round(r_out, 4)
    elif len(rings) == 2:
        hole = _circle_fit(rings[1])
        if hole is None or abs(hole[0] - cx) > 0.5 or abs(hole[1] - cy) > 0.5:
            return
        o["kind"] = "annulus"
        o["center"] = [round(cx, 4), round(cy, 4)]
        o["r_out"] = round(r_out, 4)
        o["r_in"] = round(hole[2], 4)



def _component_of(name: str) -> str:
    """从 ``元素_组件名`` 里取出组件名（大小写保留）。"""
    for suffix in ("_EndStub", "_QubitMoat"):
        if name.endswith(suffix) or suffix.strip("_") in name:
            return suffix.strip("_")
    return name.split("_")[-1]


def _rings(shape) -> list[list[list[float]]]:
    """shapely Polygon → [[外环], [内孔...]]，单位 µm，保留 4 位小数。"""
    rings = [[[round(x * 1000.0, 4), round(y * 1000.0, 4)]
              for x, y in shape.exterior.coords]]
    for hole in shape.interiors:
        rings.append([[round(x * 1000.0, 4), round(y * 1000.0, 4)]
                      for x, y in hole.coords])
    return rings



def export(design, use_die: bool = False) -> dict:
    records = iterate_rows(design)
    if not records:
        raise RuntimeError("设计里没有可导出的几何")

    chips = {}
    for chip in sorted({r["chip"] for r in records}):
        z = chip_z_um(design, chip)
        x0, y0, x1, y1 = chip_extent_um(design, chip, records, use_die)
        size = design.chips[chip]["size"]
        t = float(design.parse_value(size["size_z"])) * 1000.0     # µm
        chips[chip] = {
            "z_um": round(z, 4),
            "ground": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)],
            "substrate": {
                "z0_um": round(z + t, 4) if t < 0 else round(z, 4),
                "dz_um": round(abs(t), 4),
                "material": MATERIAL,
            },
            "chip_size_um": [
                round(float(design.parse_value(size["size_x"])) * 1000.0, 4),
                round(float(design.parse_value(size["size_y"])) * 1000.0, 4),
            ],
        }

    # 每片芯片的"地平面区域" = 包围盒矩形 − 所有 subtract，用来判断谁真的贴着地
    from shapely.geometry import box as _boxy
    from shapely.ops import unary_union as _uu
    ground_region = {}
    for chip, info in chips.items():
        g = info["ground"]
        rect = _boxy(g[0], g[1], g[2], g[3])
        mine_neg = [r["shape"] for r in records if r["chip"] == chip and r["subtract"]]
        ground_region[chip] = rect.difference(_uu(mine_neg)) if mine_neg else rect

    objects = []
    for rec in records:
        shape = rec["shape"]
        parts = list(shape.geoms) if shape.geom_type == "MultiPolygon" else [shape]
        for i, part in enumerate(parts):
            suffix = f"_{i}" if len(parts) > 1 else ""
            contact_um = 0.0
            if not rec["subtract"] and rec["chip"] in ground_region:
                contact_um = round(
                    part.boundary.intersection(ground_region[rec["chip"]].boundary).length * 1e3, 4)
            entry = {
                "chip": rec["chip"],
                "name": f"{rec['name']}_{rec['component_name']}{suffix}",
                "subtract": bool(rec["subtract"]),
                "layer": int(rec["layer"]),
                "z_um": chips[rec["chip"]]["z_um"],
                "rings": _rings(part),
                "contact_um": contact_um,
            }
            if (contact_um > CONTACT_TOL_UM
                    and rec["component_name"] in SHORTED_COMPONENTS
                    and not rec["subtract"]):
                entry["unite_with"] = f"ground_{rec['chip']}"
            objects.append(entry)

    # ---- 负片合并成一层：ground = 矩形 − ∪(负片)，金属单独成 sheet ----
    from shapely.geometry import Polygon as _Poly2
    per_chip = {}
    keep = [o for o in objects if not o["subtract"]]
    for o in objects:
        # 带 kind 的解析对象（如 moat 圆）自己独立成对象，不参与折线合并
        if o.get("kind"):
            if o["subtract"]:
                keep.append(o)
            continue
        per_chip.setdefault(o["chip"], {"metal": [], "etch": []})
        per_chip[o["chip"]]["etch" if o["subtract"] else "metal"].append(
            _Poly2(o["rings"][0], o["rings"][1:]))
    for chip, d_ in per_chip.items():
        if not d_["etch"]:
            continue
        et = _uu(d_["etch"])
        if et.is_empty:
            continue
        parts_e = list(et.geoms) if et.geom_type == "MultiPolygon" else [et]
        for i, part in enumerate(parts_e):
            if part.area * 1e6 < 0.5:
                continue
            z = next(o["z_um"] for o in objects if o["chip"] == chip)
            keep.append({
                "chip": chip,
                "name": f"etch_{chip}" + (f"_{i}" if len(parts_e) > 1 else ""),
                "subtract": True, "layer": 1, "z_um": z,
                "rings": [[[round(x, 4), round(y, 4)] for x, y in ring.coords]
                          for ring in [part.exterior] + list(part.interiors)],
                "contact_um": 0.0,
            })
    print(f"[etch] 负片按芯片合并：{sum(1 for o in keep if o['subtract'])} 个（保持原样，未倒角）")

    objects = keep
    print(f"[etch] 负片合并为 {sum(1 for o in objects if o['subtract'])} 个（已剥掉金属）")

    # ---- 金属之间只要有正面积重叠，就是同一个导体，要 unite ----
    # （清单里的 subst 已排除；同芯片才算）
    metals = [(i, o) for i, o in enumerate(objects) if not o["subtract"]]
    part_of = {}
    for i, o in metals:
        part_of[i] = _uu([_poly_from_rings(o["rings"])]) if False else None
    # 用 rings 重建 shapely 多边形做重叠判断
    from shapely.geometry import Polygon as _Poly
    shapes = {}
    for i, o in metals:
        rings = o["rings"]
        shapes[i] = _Poly(rings[0], rings[1:])
    parent = {i: i for i, _ in metals}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for a_idx, (ia, oa) in enumerate(metals):
        for ib, ob in metals[a_idx + 1:]:
            if oa["chip"] != ob["chip"] or abs(oa["z_um"] - ob["z_um"]) > 1e-6:
                continue
            if shapes[ia].intersection(shapes[ib]).area * 1e6 > 1.0:
                union(ia, ib)

    groups = {}
    for i, _ in metals:
        groups.setdefault(find(i), []).append(i)
    for root, members in groups.items():
        if len(members) < 2:
            continue
        # 组里若有"设计上短接到地"的成员 → 整组并进地平面；否则并进面积最大的那个
        chipped = [m for m in members
                   if objects[m].get("contact_um", 0) > CONTACT_TOL_UM
                   and _component_of(objects[m]["name"]) in SHORTED_COMPONENTS]
        if chipped:
            target = f"ground_{objects[members[0]]['chip']}"
        else:
            target = objects[max(members, key=lambda k: shapes[k].area)]["name"]
        for m in members:
            if objects[m]["name"] == target:
                continue
            if _component_of(objects[m]["name"]) in NO_UNITE_COMPONENTS:
                continue
            objects[m]["unite_with"] = target

    # 端口由 exporters/export_ir.py 按 spec 生成；这里只返回几何。
    ports = []

    return {
        "meta": {
            "source": "qiskit_metal / Qaotu.src.designs.assemble.build_array()",
            "units": "um",
            "created": _dt.datetime.now().isoformat(timespec="seconds"),
            "flip_chip": FLIP_CHIP,
            "counts": {
                "chips": len(chips),
                "objects": len(objects),
                "subtract": sum(1 for o in objects if o["subtract"]),
                "ports": len(ports),
            },
        },
        "chips": chips,
        "objects": objects,
        "ports": ports,
    }


