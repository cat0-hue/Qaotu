# -*- coding: utf-8 -*-
"""干净整芯片网表：只序列化，不建模。

把已摆好的源设计翻译成一份自包含网表（段、连接、拼接声明、
种子桥、倒角特征类、端口公式、芯片计划）。唯一的 Shapely 运算是
P1 ``merge_etches``：把已经序列化、已离散的轮廓负片做一次精确
``unary_union``，结果单独写在 ``merged_etches`` 附加块；不预倒角，
不靠 simplify/buffer 改源轮廓。段（SegmentLoop）原生弧负片不参与合并。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from shapely.geometry import Polygon
from shapely.ops import unary_union

from .. import spec
from ..toolbox_metal import bridge_cache as BC
from ..toolbox_metal import bridges as BR
from ..toolbox_metal import cpw
from . import contract_rules as CR
from . import declarations as D
from .contribution import (
    instance_features,
    pf_contribution_from_decl,
    polygon_contribution_from_decl,
    resonator_contribution_from_decl,
    segment_contribution,
    segment_sheets,
    to_instance,
)

FORMAT = "qaotu-netlist"
LEGACY_FORMATS = frozenset({"qsim8-netlist"})
FORMATS = frozenset({FORMAT, *LEGACY_FORMATS})
FORMAT_VERSION = 1
KEEPOUT_MARGIN_UM = spec.BRIDGE_KEEPOUT_MARGIN_UM


def _um(design, v) -> float:
    return float(design.parse_value(v)) * 1e3


def _opt_um(design, comp, key, default=None):
    if key not in comp.options or comp.options[key] is None:
        return default
    return _um(design, comp.options[key])


def _orient_deg(comp) -> float:
    try:
        if "orientation" not in comp.options or comp.options.orientation is None:
            return 0.0
        return float(comp.options.orientation)
    except Exception:
        return 0.0


def _chip_z_um(design, chip: str) -> float:
    try:
        from ..toolbox_metal.qm_tables import chip_z_um
        return float(chip_z_um(design, chip))
    except Exception:
        size = (design.chips.get(chip) or {}).get("size") or {}
        raw = size.get("size_z") or size.get("z") or "0mm"
        try:
            return _um(design, raw)
        except Exception:
            return 0.0


def _substrate_um(design, chip: str) -> float:
    size = (design.chips.get(chip) or {}).get("size") or {}
    raw = size.get("size_z")
    if raw is not None:
        try:
            return abs(_um(design, raw))
        except Exception:
            pass
    return 500.0


def _local_to_world(x, y, ox, oy, ang_deg):
    th = math.radians(ang_deg)
    c, s = math.cos(th), math.sin(th)
    return ox + x * c - y * s, oy + x * s + y * c


def _world_to_local_ring(ring_um, ox, oy, ang_deg):
    th = -math.radians(ang_deg)
    c, s = math.cos(th), math.sin(th)
    out = []
    for x, y in ring_um:
        dx, dy = x - ox, y - oy
        out.append([round(dx * c - dy * s, 6), round(dx * s + dy * c, 6)])
    return out


def _rings_um(geom) -> list[list[list[float]]]:
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    rings = []
    for poly in polys:
        if poly.geom_type != "Polygon":
            continue
        ext = [[round(x * 1e3, 6), round(y * 1e3, 6)] for x, y in poly.exterior.coords]
        holes = [
            [[round(x * 1e3, 6), round(y * 1e3, 6)] for x, y in r.coords]
            for r in poly.interiors
        ]
        rings.append({"exterior": ext, "holes": holes})
    return rings


# =====================================================================
# 金属轮廓弧拟合（导出端）
#
# local_contours 的金属环是密折线，渲染端 `add_sheet` 会把它建成上百条
# B-rep 边，AEDT subtract 随边数线性变慢。这里在导出端把逐段可识别成
# 直线/圆弧的环压成「直线 + 原生圆弧」，写进每个 ring 的 `arc_segments`；
# `exterior` / `holes` 的点列原样保留，供渲染端回退与审计。
#
# 处理 subtract=False 的金属轮廓（Cbit / FlipUnit / 其它金属行），以及
# merge_etches 合并后的负片面（merged_surfaces）：合并边界由 Shapely union
# 产生、弧已离散成折线，只能先合并再对合并后的边界拟合（B 路线）。
# 合并面渲染端直接用 exterior/holes 建 sheet，不再过卫生，故按原样拟合。
#
# 拟合在「卫生后的环」上做：渲染端 construct_sheets/contour_rings 实际建的就是
# 这份点列（与 merge_etches 同一份卫生算法）。不能用未卫生的 exterior 拟合——
# 那样会把卫生已经消掉的伪针重新带回来（u2–u8 Cbit 焊盘实测差 0.249 µm）。
#
# 门禁（整环全过才写）：
#   * 把弧按点的角度回采样，到点的最大偏差 <= policy.dev_um；
#   * 整环面积变化 <= policy.area_rel、重建多边形与原多边形的对称差面积
#     <= policy.sym_rel；
#   * Hausdorff 距离 <= policy.haus_um；
#   * 段数至少减半（ARC_MIN_REDUCTION）。
# 任何一段失败，整环不写；渲染端没有 `arc_segments` 时走原密折线。
#
# 策略（FitPolicy）：
#   * shared：内置 kind 与共享边界的合并面。对称差上限 1e-4，合并面再加
#     段数上限 8（见 MERGED_ARC_MAX_SEGMENTS），保持与相邻切片共边严格重合。
#   * free：导入组件（kind 不在 BUILTIN_FIT_KINDS）。门禁为最大点偏差 /
#     Hausdorff <= 0.05 µm、面积 <= 1e-4、对称差 <= 5e-4，不限段数。
#     上游 ReadoutResFC 金属环实测对称差 1.3e-4，需要这一档。
# 直线与圆弧仍走同一条贪心路径，策略只改门禁，不改算法。
# =====================================================================

ARC_FIT_TOL_UM = 0.005        # 内部拟合接受阈值；比 0.05 门禁更严，给面积留余量
ARC_GATE_DEV_UM = 0.05
ARC_GATE_AREA_REL = 1e-4      # 0.01%
ARC_GATE_SYM_REL_FREE = 5e-4
ARC_GATE_HAUS_UM = 0.05
ARC_MIN_REDUCTION = 2.0       # 至少减半，否则不写（Cbit 焊盘约 2.07x）
ARC_RECON_STEP_UM = 0.02


@dataclass(frozen=True)
class FitPolicy:
    """弧拟合门禁；``merged_max_segments`` 仅合并面使用，None 表示不限。"""

    name: str
    dev_um: float
    area_rel: float
    sym_rel: float
    haus_um: float
    min_reduction: float
    merged_max_segments: int | None


# 只给“近圆”合并面写弧：段数超过这个值的合并面通常与相邻切片共边，
# 弧的微小偏差会让边界不再严格重合，--keep-etch 的 etch 合组 Unite 会失败。
# C 片的合并面与 cut_uN_res 共边 31.6 µm，Q 片的近圆面不与他物相接。
MERGED_ARC_MAX_SEGMENTS = 8

FIT_SHARED = FitPolicy(
    name="shared", dev_um=ARC_GATE_DEV_UM, area_rel=ARC_GATE_AREA_REL,
    sym_rel=ARC_GATE_AREA_REL, haus_um=ARC_GATE_HAUS_UM,
    min_reduction=ARC_MIN_REDUCTION,
    merged_max_segments=MERGED_ARC_MAX_SEGMENTS)
FIT_FREE = FitPolicy(
    name="free", dev_um=ARC_GATE_DEV_UM, area_rel=ARC_GATE_AREA_REL,
    sym_rel=ARC_GATE_SYM_REL_FREE, haus_um=ARC_GATE_HAUS_UM,
    min_reduction=ARC_MIN_REDUCTION, merged_max_segments=None)

def fit_policy_for(kind: str, meta: dict | None = None) -> FitPolicy:
    """旧签名兼容：按 kind/``metadata['qaotu'].fit`` 选策略。"""
    override = (meta or {}).get("fit")
    if override is not None:
        return _fit_policy(override)
    return FIT_SHARED if kind in D.BUILTIN_DECLARATIONS else FIT_FREE


def fit_policy_for_decl(decl: dict) -> FitPolicy:
    """按声明选弧拟合门禁；缺省 shared（内置预填保证）。"""
    return _fit_policy(decl.get("fit") or "shared")


def _fit_policy(name: str) -> FitPolicy:
    if name == "free":
        return FIT_FREE
    if name == "shared":
        return FIT_SHARED
    raise ValueError(f"metadata['qaotu'].fit 须为 free/shared，实际 {name!r}")


def _solve3(mat, rhs):
    """3x3 高斯消元；奇异返回 None。"""
    m = [list(mat[i]) + [rhs[i]] for i in range(3)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-18:
            return None
        m[col], m[pivot] = m[pivot], m[col]
        pv = m[col][col]
        for j in range(col, 4):
            m[col][j] /= pv
        for r in range(3):
            if r == col:
                continue
            f = m[r][col]
            if f:
                for j in range(col, 4):
                    m[r][j] -= f * m[col][j]
    return [m[i][3] for i in range(3)]


def _kasa_circle(pts):
    """最小二乘圆（Kasa 代数拟合）：返回 (cx, cy, r)，退化返回 None。"""
    n = len(pts)
    if n < 3:
        return None
    sx = sy = sxx = syy = sxy = sxz = syz = sz = 0.0
    for x, y in pts:
        z = x * x + y * y
        sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y
        sxz += x * z; syz += y * z; sz += z
    sol = _solve3([[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]],
                  [-sxz, -syz, -sz])
    if not sol:
        return None
    d, e, f = sol
    cx, cy = -d / 2.0, -e / 2.0
    v = cx * cx + cy * cy - f
    if v <= 0:
        return None
    return cx, cy, math.sqrt(v)


def _constrain_circle(p0, p1, cx, cy):
    """把圆心投到 p0-p1 中垂线上，使圆弧严格过原始端点；返回 (c, r)。"""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    chord = math.hypot(dx, dy)
    if chord < 1e-9:
        return None
    mx, my = (p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0
    nx, ny = -dy / chord, dx / chord
    t = (cx - mx) * nx + (cy - my) * ny
    c = (mx + t * nx, my + t * ny)
    return c, math.dist(p0, c)


def _line_fit(win, tol):
    p0, p1 = win[0], win[-1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    length = math.hypot(dx, dy)
    if length < 1e-12:
        return None
    nx, ny = -dy / length, dx / length
    dev = max(abs((x - p0[0]) * nx + (y - p0[1]) * ny) for x, y in win)
    if dev > tol:
        return None
    return {"kind": "line", "p0": [p0[0], p0[1]], "p1": [p1[0], p1[1]],
            "_dev": dev}


def _sweep(a0, a1, ccw):
    d = a1 - a0
    if ccw:
        while d <= 0:
            d += 2.0 * math.pi
    else:
        while d >= 0:
            d -= 2.0 * math.pi
    return d


def _in_sweep(p, a0, a1, ccw, c):
    angle = math.atan2(p[1] - c[1], p[0] - c[0])
    if ccw:
        return (angle - a0) % (2.0 * math.pi) <= (a1 - a0) % (2.0 * math.pi) + 1e-12
    return (a0 - angle) % (2.0 * math.pi) <= (a0 - a1) % (2.0 * math.pi) + 1e-12


def _arc_fit(win, tol):
    """一段点 -> 过首尾端点的最小二乘圆弧；过门禁返回段字典。"""
    if len(win) < 3:
        return None
    p0, p1 = win[0], win[-1]
    if math.dist(p0, p1) < 1e-9:
        return None
    fit = _kasa_circle(win)
    if not fit:
        return None
    con = _constrain_circle(p0, p1, fit[0], fit[1])
    if not con:
        return None
    c, r = con
    dev = max(abs(math.dist(p, c) - r) for p in win)
    if dev > tol:
        return None
    a0 = math.atan2(p0[1] - c[1], p0[0] - c[0])
    a1 = math.atan2(p1[1] - c[1], p1[0] - c[0])
    amid = math.atan2(win[len(win) // 2][1] - c[1], win[len(win) // 2][0] - c[0])
    ccw = (amid - a0) % (2.0 * math.pi) <= (a1 - a0) % (2.0 * math.pi)
    if abs(_sweep(a0, a1, ccw)) > math.pi - 1e-9:
        # 单段不超过半圆：AEDT 三点弧更稳，也避免首尾重合的整圆歧义。
        return None
    for p in win:
        if not _in_sweep(p, a0, a1, ccw, c):
            return None
    # 折线每条边都必须贴着弧（弧高 <= tol），否则圆弧会跨过真实折线。
    for k in range(len(win) - 1):
        p, q = win[k], win[k + 1]
        ap = math.atan2(p[1] - c[1], p[0] - c[0])
        aq = math.atan2(q[1] - c[1], q[0] - c[0])
        dth = ((aq - ap) if ccw else (ap - aq)) % (2.0 * math.pi)
        if dth > math.pi:
            return None
        if r * (1.0 - math.cos(dth / 2.0)) > tol:
            return None
    return {"kind": "arc", "p0": [p0[0], p0[1]], "p1": [p1[0], p1[1]],
            "a0": a0, "a1": a1, "ccw": bool(ccw),
            "c": [c[0], c[1]], "r": r, "_dev": dev}


def _ring_body(ring):
    """去连续重复点、去闭合点，得到可索引的点列。"""
    body = []
    for p in ring or []:
        x, y = float(p[0]), float(p[1])
        if not body or abs(x - body[-1][0]) > 1e-9 or abs(y - body[-1][1]) > 1e-9:
            body.append([x, y])
    if len(body) > 1 and abs(body[0][0] - body[-1][0]) <= 1e-9 \
            and abs(body[0][1] - body[-1][1]) <= 1e-9:
        body.pop()
    return body


def _turn_angle(body, i):
    n = len(body)
    a, b, c = body[i - 1], body[i], body[(i + 1) % n]
    u = (b[0] - a[0], b[1] - a[1])
    v = (c[0] - b[0], c[1] - b[1])
    lu, lv = math.hypot(*u), math.hypot(*v)
    if lu == 0 or lv == 0:
        return 0.0
    return abs(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]))


def _fit_ring_segments(body):
    """贪心切成最长的直线/圆弧段；返回 (segs, maxdev) 或 None。"""
    n = len(body)
    if n < 12:
        return None
    # 从最尖的角开始，避免把一段弧从中间劈开。
    start = max(range(n), key=lambda i: _turn_angle(body, i))
    seq = [body[(start + k) % n] for k in range(n + 1)]
    segs = []
    i = 0
    while i < n:
        candidates = []
        for fn, min_edges in ((_line_fit, 1), (_arc_fit, 2)):
            e = i + min_edges
            best = None
            while e <= n:
                seg = fn(seq[i:e + 1], ARC_FIT_TOL_UM)
                if seg is None:
                    break
                best = (e, seg)
                e += 1
            if best is not None:
                candidates.append(best)
        if not candidates:
            # 退化边：强制一条单边直线，保证前进且不吞几何。
            if i + 1 > n or math.dist(seq[i], seq[i + 1]) <= 1e-12:
                return None
            seg = {"kind": "line", "p0": [seq[i][0], seq[i][1]],
                   "p1": [seq[i + 1][0], seq[i + 1][1]], "_dev": 0.0}
            best_e = i + 1
            best_seg = seg
        else:
            # 同样长度时优先直线（更稳、更少弧）。
            best_e, best_seg = max(candidates, key=lambda t: (t[0], t[1]["kind"] == "line"))
        if best_e <= i:
            return None
        segs.append(best_seg)
        i = best_e
    if len(segs) < 2:
        return None
    for k, seg in enumerate(segs):
        nxt = segs[(k + 1) % len(segs)]
        if math.dist(seg["p1"], nxt["p0"]) > 1e-6:
            return None
    maxdev = max(seg.pop("_dev") for seg in segs)
    return segs, maxdev


def _segments_to_points(segs, step_um=ARC_RECON_STEP_UM):
    """由直线 + 圆弧段重建细折线（不重复首点），用于面积/偏差门禁。"""
    pts = []
    for seg in segs:
        if seg["kind"] == "line":
            pts.append((seg["p0"][0], seg["p0"][1]))
            continue
        c, r = seg["c"], seg["r"]
        a0, a1 = seg["a0"], seg["a1"]
        d = _sweep(a0, a1, seg["ccw"])
        n = max(2, int(math.ceil(abs(d) * r / max(step_um, 1e-9))))
        for k in range(n):
            a = a0 + d * k / n
            pts.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > 1e-9:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) <= 1e-9:
        out.pop()
    return out


def _arc_ring_passes(body, segs, maxdev, policy=FIT_SHARED):
    if maxdev > policy.dev_um:
        return False
    if len(segs) * policy.min_reduction > len(body):
        return False
    orig = Polygon(body)
    recon = Polygon(_segments_to_points(segs))
    if not orig.is_valid or not recon.is_valid or orig.area <= 0:
        return False
    area_rel = abs(recon.area - orig.area) / orig.area
    sym_rel = orig.symmetric_difference(recon).area / orig.area
    if area_rel > policy.area_rel or sym_rel > policy.sym_rel:
        return False
    return orig.hausdorff_distance(recon) <= policy.haus_um


def _hygienic_metal_ring(ring):
    """与渲染端同一份卫生算法处理金属环；失败返回 None（该环不拟合）。"""
    try:
        return _hygienic_rings([ring], float(spec.HYGIENE_COLLAPSE_UM),
                               float(spec.HYGIENE_KEEP_EDGE_UM))[0]
    except ValueError:
        return None


def _fit_ring_arcs(ring, policy=FIT_SHARED):
    """整环弧拟合（在卫生后的点列上）；任一段或门禁失败返回 None。"""
    body = _ring_body(ring)
    fitted = _fit_ring_segments(body)
    if not fitted:
        return None
    segs, maxdev = fitted
    # 渲染端靠 close_surface 补最后一段直线；至少留一条直线才能安全收口。
    if not any(seg["kind"] == "line" for seg in segs):
        return None
    if not _arc_ring_passes(body, segs, maxdev, policy):
        return None
    return segs


def _fit_small_ring(ring, policy=FIT_SHARED):
    """合并面拟合；shared 追加段数上限，free 不限段数（保留折线即 None）。"""
    segs = _fit_ring_arcs(ring, policy)
    if not segs:
        return None
    if policy.merged_max_segments is not None \
            and len(segs) > policy.merged_max_segments:
        return None
    return segs


def _fit_surface_arcs(surfaces, policy=FIT_SHARED):
    """给合并面的外环/孔拟合弧段；整环失败或门禁不写，点列不动。

    与 ``local_rings`` 同 schema：``arc_segments`` 对应外环，``hole_arc_segments``
    与 ``holes`` 逐项对齐，没有弧的孔为 None。shared 策略只接受近圆面（段数
    ≤ MERGED_ARC_MAX_SEGMENTS）：多段合并面与相邻切片共边，弧偏差会破坏
    严格重合，导致 --keep-etch 的 etch 合组 Unite 失败。free 用于导入组件的
    合并面，不限段数。
    """
    for surf in surfaces:
        extr = _fit_small_ring(surf.get("exterior") or [], policy)
        if extr:
            surf["arc_segments"] = extr
        holes = surf.get("holes") or []
        if holes:
            hole_arcs = [_fit_small_ring(h, policy) for h in holes]
            if any(hole_arcs):
                surf["hole_arc_segments"] = hole_arcs
    return surfaces


def _cut_intervals(x0: float, x1: float, keepouts: list[tuple[float, float]]):
    lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
    iv = [(lo, hi)]
    for a, b in sorted((min(p), max(p)) for p in keepouts):
        nxt = []
        for u, v in iv:
            if b <= u or a >= v:
                nxt.append((u, v))
                continue
            if a > u:
                nxt.append((u, a))
            if b < v:
                nxt.append((b, v))
        iv = [(u, v) for u, v in nxt if v - u > 1e-9]
    return iv


def _seed_from_spread(tag, interval, size_key, yc, orient="x", end_clear=0.0,
                      extra=None):
    a, b = interval
    lo, hi = a + end_clear, b - end_clear
    if hi - lo <= 0:
        xs, pitch = [], BR.PITCH
    else:
        xs, pitch = BR.spread(lo, hi)
    seed = {
        "segment": tag,
        "interval": [round(a, 6), round(b, 6)],
        "end_clear_um": end_clear,
        "pitch": pitch,
        "n": len(xs),
        "seed": {"s0_um": round(xs[0], 6), "y_um": round(yc, 6)} if xs else None,
        "size_key": size_key,
        "orientation": orient,
    }
    if extra:
        seed.update(extra)
    return seed


# =====================================================================
# P1：精确合并负片（v1 可选附加块）
#
# 只合并 local_contours 里已离散的 subtract 环；15 张 SegmentLoop 原生弧
# 负片（PF 缝隙 + 谐振器切口）保持 raw。导出端必须用与渲染端
# construct_sheets/contour_rings 相同的环卫生算法，合并结果才能和
# 原始绘制逐点一致。P2 再把两边收敛为一份共享纯实现；本文件的副本
# 由 test_merged_etch 钉住。
# =====================================================================

_NEEDLE_MAX_DEG = 5.0


def _ring_len(a, b) -> float:
    return ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5


def _drop_needle_vertices(ring, width_um: float, max_deg: float = _NEEDLE_MAX_DEG):
    """去掉零宽回折顶点；与 out/build_hfss.drop_needle_vertices 同算法。"""
    pts = [tuple(map(float, p)) for p in ring]
    closed = len(pts) > 1 and pts[0] == pts[-1]
    if closed:
        pts = pts[:-1]
    cos_max = math.cos(math.radians(max_deg))
    changed = True
    while changed and len(pts) > 3:
        changed = False
        n = len(pts)
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            u = (a[0] - b[0], a[1] - b[1])
            v = (c[0] - b[0], c[1] - b[1])
            lu, lv = math.hypot(*u), math.hypot(*v)
            if lu == 0 or lv == 0:
                continue
            if (u[0] * v[0] + u[1] * v[1]) / (lu * lv) < cos_max:
                continue
            (s, ls), (l, ll) = sorted(((u, lu), (v, lv)), key=lambda t: t[1])
            width = abs(s[0] * l[1] - s[1] * l[0]) / ll
            if width < width_um:
                del pts[i]
                changed = True
                break
    if closed:
        pts.append(pts[0])
    return [list(p) for p in pts]


def _collapse_ring(ring, threshold_um: float, keep_min_edge_um: float):
    """锚点感知的伪边塌缩；与 out/build_hfss.collapse_pseudo_edges 同算法。

    与 toolbox_metal/hygiene 的简化版不同：真实直边端点/弧切点作为锚点
    永不删除，短边另一端才是被删的离散点。Cbit 的 23° 尖角与 C/D 切点
    依赖这个差别。
    """
    thr = float(threshold_um) - 1e-15
    keep = float(keep_min_edge_um) - 1e-15
    if threshold_um >= keep_min_edge_um - 1e-15:
        raise ValueError(
            f"hygiene abort: collapse threshold {threshold_um} µm would delete "
            f"protected edges (>= {keep_min_edge_um} µm)")
    pts = [tuple(p) for p in ring]
    closed = len(pts) >= 2 and pts[0] == pts[-1]
    body = list(pts[:-1] if closed else pts)
    changed = True
    guard = 0
    while changed:
        guard += 1
        if guard > 100000:
            raise ValueError("hygiene abort: collapse did not terminate")
        changed = False
        n = len(body)
        if n < 3:
            raise ValueError("hygiene abort: ring collapsed below 3 vertices")
        kept = [body[0]]
        anchor = [not closed or _ring_len(body[-1], body[0]) >= keep]
        for k in range(1, n):
            p = body[k]
            a = kept[-1]
            length = _ring_len(a, p)
            if length < thr:
                if length >= keep:
                    raise ValueError("hygiene abort: would delete a protected edge")
                nxt = body[k + 1] if k + 1 < n else (body[0] if closed else None)
                p_anchor = nxt is None or _ring_len(p, nxt) >= keep
                if p_anchor:
                    if anchor[-1]:
                        raise ValueError(
                            "hygiene abort: short edge between two real edges")
                    kept[-1] = p
                    anchor[-1] = True
                changed = True
                continue
            kept.append(p)
            anchor.append(length >= keep)
        if closed and len(kept) >= 2:
            length = _ring_len(kept[-1], kept[0])
            if 0 < length < thr:
                if length >= keep:
                    raise ValueError("hygiene abort: would delete a protected edge")
                last_anchor = len(kept) >= 2 and _ring_len(kept[-2], kept[-1]) >= keep
                first_anchor = _ring_len(kept[0], kept[1]) >= keep
                if last_anchor and first_anchor:
                    raise ValueError("hygiene abort: short edge between two real edges")
                if last_anchor:
                    kept.pop(0)
                else:
                    kept.pop()
                changed = True
        if len(kept) < 3:
            raise ValueError("hygiene abort: ring collapsed below 3 vertices")
        body = kept
    if closed:
        body = body + [body[0]]
    return [list(p) for p in body]


def _hygienic_rings(local_rings, threshold_um, keep_min_edge_um):
    out = []
    for ring in local_rings:
        ring = _drop_needle_vertices(ring, threshold_um)
        out.append(_collapse_ring(ring, threshold_um, keep_min_edge_um))
    return out


def _ordered_members(members: list) -> list:
    """按声明 ``order`` 排单元成员；同序号保持声明顺序（稳定排序）。"""
    return sorted(members, key=lambda m: m[2].get("order", 0))


def _raw_declarations(design) -> dict[str, dict]:
    """所有带 ``metadata["qaotu"]`` 的组件声明（未归一）。"""
    out: dict[str, dict] = {}
    for name, comp in design.components.items():
        meta = (getattr(comp, "metadata", None) or {}).get("qaotu")
        if meta:
            out[str(name)] = dict(meta)
    return out


def _design_declaration_meta(design) -> dict:
    meta = (getattr(design, "metadata", None) or {}).get("qaotu")
    return dict(meta) if isinstance(meta, dict) else {}


def _v2_requested(design, contract_v2: bool) -> bool:
    """显式开关或任一组件 ``schema >= 2`` 时启用声明路径。"""
    if contract_v2:
        return True
    return any(D.schema_of(meta) >= 2
               for meta in _raw_declarations(design).values())


def _declared_components(design):
    """读 ``QComponent.metadata["qaotu"]`` 声明，返回网表所需的组件集合。

    返回 ``(host_name, host_comp, host_decl, units, loose)``：``units`` 是
    ``[{"unit": i, "members": [(name, comp, decl), ...]}]``，按 unit 升序；
    ``loose`` 是没有单元归属的 ``(name, comp, decl)``，按声明顺序。
    没有声明的组件不导出；声明冲突或缺少 ``role=bus_host`` 时报错。
    单元只按 ``slot`` 判重，不认 ``kind`` 或组件名。
    """
    declared: list[tuple[str, object, dict]] = []
    raw = _raw_declarations(design)
    for name, comp in design.components.items():
        name = str(name)
        meta = raw.get(name)
        if not meta:
            continue
        decl = D.normalize(meta, name)
        declared.append((name, comp, decl))

    hosts = [item for item in declared
             if item[2].get("role") == "bus_host"]
    if len(hosts) != 1:
        raise ValueError(
            f"须恰好声明一个 role=bus_host（锚点），实际 {len(hosts)} 个")
    host_name, host_comp, host_decl = hosts[0]

    by_unit: dict[int, list] = {}
    loose: list[tuple[str, object, dict]] = []
    for name, comp, decl in declared:
        if decl is host_decl:
            continue
        unit = decl.get("unit")
        if decl.get("role") == "unit_member" and unit is not None:
            if not isinstance(unit, int):
                raise ValueError(f"{name}: unit 须是整数或 None")
            by_unit.setdefault(unit, []).append((name, comp, decl))
        else:
            loose.append((name, comp, decl))

    units = []
    for unit in sorted(by_unit):
        members = by_unit[unit]
        seen: dict[str, str] = {}
        for name, _comp, decl in members:
            slot = str(decl.get("slot") or "")
            if slot in seen:
                raise ValueError(
                    f"unit={unit} 的 slot {slot!r} 声明了两次"
                    f"（{seen[slot]} / {name}）")
            seen[slot] = name
        units.append({"unit": unit, "members": _ordered_members(members)})
    return host_name, host_comp, host_decl, units, loose


def _contribution(design, name: str, comp, decl: dict, unit,
                  metal_recipe: str | None = None):
    """按声明能力分派贡献函数；几何形态只看 ``contributor`` / 配方名。"""
    recipe = decl.get("sheets_recipe")
    if recipe == "cpw.purcell_filter":
        return pf_contribution_from_decl(design, comp, name, decl)
    if recipe == "cpw.meander_hanger":
        return resonator_contribution_from_decl(design, comp, name, decl, unit=unit)
    if decl.get("contributor") == "segments":
        return segment_contribution(design, comp, name, decl, unit=unit)
    return polygon_contribution_from_decl(design, comp, name, decl, unit=unit,
                                          metal_recipe=metal_recipe)


def _polygon_in_world(local_rings, frame):
    ang, ox, oy = frame
    rings = []
    for ring in local_rings:
        rings.append([_local_to_world(float(x), float(y), ox, oy, ang) for x, y in ring])
    exterior = list(rings[0])
    if exterior and exterior[0] == exterior[-1]:
        exterior = exterior[:-1]
    holes = []
    for h in rings[1:]:
        if h and h[0] == h[-1]:
            h = h[:-1]
        if len(h) >= 3:
            holes.append(h)
    return Polygon(exterior, holes)


def _geometry_rings(geom) -> list[dict]:
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    out = []
    for poly in polys:
        if poly.geom_type != "Polygon" or poly.is_empty:
            continue
        out.append({
            "exterior": [[float(x), float(y)] for x, y in poly.exterior.coords],
            "holes": [[[float(x), float(y)] for x, y in r.coords]
                      for r in poly.interiors],
        })
    return out


COEDGE_MIN_UM = 1e-3


def _raw_sheet_polys(instances):
    """组内实例的 subtract 段式负片（世界坐标多边形），用于共边检查。"""
    polys = []
    for inst in instances:
        ang, ox, oy = cpw._inst_frame(inst)
        for sh in inst.get("sheets") or []:
            if not sh.get("subtract"):
                continue
            try:
                ring = cpw.segments_to_ring(sh["segments"])
                pts = cpw.transform_points(
                    [tuple(p) for p in ring], ang, ox, oy)
                poly = Polygon(pts)
            except Exception:                               # noqa: BLE001
                continue
            if poly.is_valid and not poly.is_empty:
                polys.append(poly)
    return polys


def _shares_boundary(merged, instances):
    """合并面与组内段式负片有正长度边界交叠 = 共边（free 须退回 shared）。"""
    raws = _raw_sheet_polys(instances)
    if not raws:
        return False
    try:
        edge = merged.boundary.intersection(unary_union(raws).boundary)
        return edge.length > COEDGE_MIN_UM
    except Exception:                                       # noqa: BLE001
        # 判定不了就按共边处理，宁可放弃弧也不破坏严格重合。
        return True


def merge_etches(instances: list[dict], hygiene: dict | None = None,
                 decls: dict[str, dict] | None = None) -> list[dict]:
    """把 local_contours 的 subtract 负片按组做精确 Shapely union。

    只合并已离散的 ``local_rings``；renderer 的 segment 原生弧负片不在
    这里，保持 raw。任一环非法/union 失败 → 该组 ``status="fallback"``、
    ``merged_surfaces=[]``，渲染端整组回退原始路径。

    组内只要有一个实例声明 ``fit=free``（旧网表回退内置 kind 集合），该组
    合并面走 free 拟合；若 free 面与组内段式负片共边，退回 shared（保住
    ``--keep-etch`` 的 Unite 严格重合）。
    """
    hyg = hygiene or {}
    thr = float(hyg.get("threshold_um", spec.HYGIENE_COLLAPSE_UM))
    keep = float(hyg.get("keep_min_edge_um", spec.HYGIENE_KEEP_EDGE_UM))
    buckets: dict[str, dict] = {}

    for inst in instances:
        group = inst.get("etch_group")
        if not group:
            raise ValueError(f"{inst.get('name')}: 缺 etch_group，负片没有合并组")
        chip = str(inst.get("chip"))
        z = float(inst.get("z_um", 0.0))
        frame = (float(inst.get("orientation_deg", 0.0)),
                 float(inst.get("pos_x_um", 0.0)),
                 float(inst.get("pos_y_um", 0.0)))
        b = buckets.get(group)
        if b is None:
            b = buckets[group] = {
                "group": group, "chip": chip, "z_um": z,
                "polys": [], "provenance": [], "raw_parts": [],
                "raw_points": 0, "raw_n": 0, "error": None,
                "free_fit": False, "members": [],
            }
        elif b["chip"] != chip or abs(b["z_um"] - z) > 1e-9:
            raise ValueError(f"{group}: 同组实例的 chip/z 不一致（{b['chip']} vs {chip}）")
        b["members"].append(inst)
        decl = (decls or {}).get(str(inst.get("name"))) or {}
        if decl:
            if decl.get("fit") == "free":
                b["free_fit"] = True
        elif inst.get("kind") not in D.BUILTIN_DECLARATIONS:
            b["free_fit"] = True
        # segment 原生弧负片的名字由实例 ``sheets`` 声明，不再按 kind 拼。
        b["raw_parts"].extend(
            str(sh["name"]) for sh in inst.get("sheets") or []
            if sh.get("subtract"))
        for row in inst.get("local_contours") or []:
            if not row.get("subtract"):
                continue
            lrs = row.get("local_rings") or []
            for k, lr in enumerate(lrs):
                serialized = [lr["exterior"]] + list(
                    lr.get("holes") or lr.get("interiors") or [])
                b["raw_points"] += sum(len(r) for r in serialized)
                b["raw_n"] += 1
                suffix = "" if len(lrs) == 1 else f"_{k}"
                b["provenance"].append(f"{row['row']}_{inst['name']}{suffix}")
                try:
                    good = _hygienic_rings(serialized, thr, keep)
                    poly = _polygon_in_world(good, frame)
                    if not poly.is_valid or poly.is_empty:
                        raise ValueError("invalid contour polygon")
                except Exception as exc:                    # noqa: BLE001
                    b["error"] = f"{type(exc).__name__}: {exc}"
                    continue
                b["polys"].append(poly)

    groups = []
    for b in buckets.values():
        if b["raw_n"] == 0:
            # 没有轮廓负片的芯片只有 segment 原生弧负片；不生成合并组，
            # 避免渲染端把空组当成 fallback failure。
            continue
        status = "ok"
        merged: list[dict] = []
        merged_points = 0
        if b["error"] or not b["polys"]:
            status = "fallback"
        else:
            try:
                union = unary_union(b["polys"])
                if union.is_empty or not union.is_valid:
                    raise ValueError("union produced empty/invalid geometry")
            except Exception as exc:                        # noqa: BLE001
                status = "fallback"
                b["error"] = f"{type(exc).__name__}: {exc}"
            else:
                policy = FIT_FREE if b["free_fit"] else FIT_SHARED
                if policy is FIT_FREE and _shares_boundary(union, b["members"]):
                    # 弧偏差会破坏与段式负片的严格重合，宁可放弃弧。
                    print(f"[merge] {b['group']}: free 合并面与段式负片共边，退回 shared")
                    policy = FIT_SHARED
                merged = _fit_surface_arcs(_geometry_rings(union), policy)
                if not merged:
                    status = "fallback"
                merged_points = sum(
                    len(s["exterior"]) + sum(len(h) for h in s["holes"]) for s in merged)
        groups.append({
            "group": b["group"],
            "chip": b["chip"],
            "z_um": b["z_um"],
            "merged_surfaces": merged if status == "ok" else [],
            "raw_parts": sorted(set(b["raw_parts"])),
            "status": status,
            "fidelity": "exact",
            "sagitta_um": 0.0,
            "provenance": b["provenance"],
            "raw_n": b["raw_n"],
            "raw_points": b["raw_points"],
            "merged_points": merged_points,
            "error": b["error"],
        })
    return groups


_merge_etches_impl = merge_etches


def _connections(instances: list[dict], decls: dict[str, dict],
                 host_name: str) -> list[dict]:
    """汇总组件声明的连接；旧网表回退按 slot 合成同形连接。"""
    out: list[dict] = []
    for inst in instances:
        decl = decls.get(str(inst.get("name"))) or {}
        for conn in decl.get("connections") or []:
            out.append(dict(conn))
    if out:
        return out
    # 兼容：v1 声明没有 connections 时，按 slot 还原旧规则。
    by_unit: dict[int, dict[str, str]] = {}
    for name, decl in decls.items():
        unit = decl.get("unit")
        slot = decl.get("slot")
        if unit is None or not slot:
            continue
        by_unit.setdefault(int(unit), {})[str(slot)] = name
    for unit in sorted(by_unit):
        slots = by_unit[unit]
        res = slots.get("resonator")
        if not res:
            continue
        cbit = slots.get("cbit")
        if cbit is not None:
            out.append({"from": f"{res}.end", "to": f"{cbit}.feed",
                        "rule": "centerline_align"})
        out.append({"from": f"{res}.coupling", "to": f"{host_name}.bus",
                    "rule": "coupled_not_united", "gap_from": "bus"})
    return out


def _slot_names(units: list[dict], slot: str) -> list[str]:
    out = []
    for u in units:
        for name, _comp, decl in u["members"]:
            if decl.get("slot") == slot:
                out.append(name)
    return out


def _fillet_classes_from_design(items: list) -> list[dict]:
    out = []
    for item in items:
        if not isinstance(item, dict) or not item.get("class"):
            continue
        entry = {
            "class": item["class"],
            "radius_um": float(item.get("radius_um",
                                        spec.POST_SPLICE_FILLET_UM)),
            "after": item.get("after", "unite_ground"),
            "per": item.get("per", "unit"),
            "count_per": int(item.get("count_per", 1)),
        }
        if item.get("method"):
            entry["method"] = item["method"]
        out.append(entry)
    return out


def _fillet_classes_from_decls(decls: dict[str, dict]) -> list[dict]:
    items = []
    seen = set()
    for decl in decls.values():
        for item in decl.get("fillet") or []:
            cls = item.get("class") if isinstance(item, dict) else item
            if not cls or cls in seen:
                continue
            seen.add(cls)
            items.append({
                "class": cls,
                "radius_um": spec.POST_SPLICE_FILLET_UM,
                "after": (item.get("after", "unite_ground")
                          if isinstance(item, dict) else "unite_ground"),
                "per": (item.get("per", "unit")
                        if isinstance(item, dict) else "unit"),
                "count_per": (int(item.get("count_per", 1))
                              if isinstance(item, dict) else 1),
                "method": (item.get("method") if isinstance(item, dict) else None),
                "_order": (item.get("order", 0) if isinstance(item, dict) else 0),
            })
    items.sort(key=lambda e: e["_order"])
    out = []
    for e in items:
        e.pop("_order", None)
        if e.get("method") is None:
            e.pop("method", None)
        out.append(e)
    return out


def _splice(units: list[dict], pf: dict, decls: dict[str, dict],
            design_meta: dict | None = None,
            keepouts=None, seed_cs=None, v2: bool = False) -> dict:
    n_units = len(units)
    res_names = _slot_names(units, "resonator")
    cbit_names = _slot_names(units, "cbit")
    stub_ids = [s["id"] for s in pf["segments"] if s["role"] == "stub"]
    n_stubs = int(pf.get("n_stubs", len(stub_ids)))
    members = stub_ids + ["bus", "ground_C_chip"]
    meta = design_meta or {}
    if meta.get("fillet"):
        fillet_classes = _fillet_classes_from_design(meta["fillet"])
    else:
        fillet_classes = _fillet_classes_from_decls(decls)
    pending = []
    pf_group = {
        "name": "pf_metal",
        "description": "stub → bus → ground",
        "pairwise_unite": True,
        "members": members,
        "order": members,
    }
    if v2:
        pf_group["primary"] = True
        pf_group["joins"] = [
            {"blank": "bus", "tools": stub_ids},
            {"blank": "ground_C_chip", "tools": ["bus"]},
        ]
    merge_groups = [pf_group]
    if res_names:
        group = {
            "name": "res_short_ground",
            "description": "谐振器耦合段近端与地共边（短路端）→ 与地 unite",
            "pairwise_unite": True,
            "members": res_names + ["ground_C_chip"],
            "order": res_names + ["ground_C_chip"],
        }
        if v2:
            group["joins"] = [{"blank": "ground_C_chip", "tools": res_names}]
        merge_groups.append(group)
    if cbit_names:
        pads = [f"{n}.pad" for n in cbit_names]
        group = {
            "name": "cbit_pad_ground",
            "description": "Cbit 焊盘经颈部接谐振器末端（与旧 JSON unite_with=ground_C_chip 一致）→ 与地 unite",
            "pairwise_unite": True,
            "members": pads + ["ground_C_chip"],
            "order": pads + ["ground_C_chip"],
        }
        if v2:
            group["joins"] = [{"blank": "ground_C_chip", "tools": pads}]
        merge_groups.append(group)
    merge_groups.append({
        "name": "q_layer",
        "unite_with": None,
        "note": "Q 层金属不与地 unite",
    })
    return {
        "merge_groups": merge_groups,
        "merge_order": members,
        "pairwise_unite": True,
        "notes": "渲染端先减负片，再按 members 两两 unite（支节→总线→地）",
        "keepouts": list(keepouts or []),
        "seed_cs": list(seed_cs or []),
        "fillet": {
            "radius_um": spec.POST_SPLICE_FILLET_UM,
            "after": "unite",
            "method": "feature_class",
            "classes": fillet_classes,
            "pending": pending,
            "exclude": [
                "already_radiused",
                "turn_fillet_25um",
                "cbit_neck_AB",
                "pf_stub_R",
            ],
        },
        "fillet_features": fillet_classes,
        "fillet_feature_classes": fillet_classes,
        "already_radiused": [
            "turn_fillet_25um",
            "cbit_neck_AB",
            "pf_stub_R",
        ],
        "chip_extents": {
            "margin_mm": 0.4,
            "flip_covers_base_gap_mm": 0.15,
            "min_size_mm": 2.0,
            "top_inset_from_lbus": True,
            "note": "计划数字；外形由渲染执行",
        },
        "n_stubs": n_stubs,
        "n_units": n_units,
    }


_CACHE_WARNED = False


def _resolve_bridges(spans: list[dict], keepouts: list[dict],
                     size_slots: dict, bridge_mode: str,
                     first_unit=None, use_cache=True, cache_dir=None) -> dict:
    """把组件声明的桥跨度解析成种子（原 ``_bridge_seeds`` 的通用版）。

    总线 / 支节 / 谐振器一律按 span 顺序处理，尺寸取自声明的 ``size_slots``；
    不再按组件名或 PF 参数分支。输出结构与旧实现逐字段相同。

    ``use_cache`` 时按全部布桥输入算 key，命中直接复用缓存块；未命中照常
    计算并写缓存。缓存只省重复计算，不改变返回结构。
    """
    global _CACHE_WARNED
    cache_key = None
    if use_cache:
        cache_key = BC.key(spans, keepouts, size_slots, bridge_mode, first_unit)
        cached = BC.load(cache_key, cache_dir)
        if cached is not None:
            block = {k: v for k, v in cached.items() if k != "schema"}
            n_seeds = len(block.get("seeds") or [])
            seats = sum(int(s.get("n") or 0) for s in block.get("seeds") or [])
            print(f"[bridges] cache hit {cache_key[:8]} "
                  f"seats={seats} seeds={n_seeds}")
            return block

    # 总线：整段按固定 pitch 排座（与现行布桥 ``bridge_layout`` 同一网格），
    # 再剔除落在耦合禁区（含 margin）里的座；剩下的连续座按自由区间分组，
    # 每组一颗种子 + 座数（DuplicateAlongLine 等距复制）。不重新均分，
    # 以免座数和位置与现行交付不一致。
    bus_keep = [(k["x_range_expanded"][0], k["x_range_expanded"][1])
                for k in keepouts]
    seeds = []
    for span in spans:
        primitive = span.get("primitive") or span.get("kind")
        if primitive == "bus":
            lo, hi = sorted((span["x0_um"], span["x1_um"]))
            grid, pitch = BR.spread(lo, hi)
            for iv in _cut_intervals(lo, hi, bus_keep):
                xs = [x for x in grid
                      if iv[0] <= x <= iv[1]
                      and not any(a <= x <= b for a, b in bus_keep)]
                seeds.append({
                    "segment": span["segment"],
                    "group": span["segment"],
                    "interval": [round(iv[0], 6), round(iv[1], 6)],
                    "end_clear_um": 0.0,
                    "pitch": pitch,
                    "n": len(xs),
                    "seed": {"s0_um": round(xs[0], 6), "y_um": 0.0} if xs else None,
                    "size_key": span["size_key"],
                    "orientation": "x",
                    "grid": "segment_fixed_pitch",
                })
        elif primitive == "stub":
            # 支节水平段：区间按从小到大排（左侧支节 x 递减）
            d, R = span["d_um"], span["R_um"]
            length = span["length_um"]
            s_ctr = length - (d - min(R, d)) - 0.5 * math.pi * min(R, d)
            xj, side, sy = span["xj_um"], span["side"], span["sy"]
            x0 = xj + side * min(R, d)
            x1 = xj + side * (min(R, d) + s_ctr)
            yc = d if sy > 0 else -d
            seeds.append(_seed_from_spread(
                span["segment"], tuple(sorted((x0, x1))), span["size_key"],
                yc=yc, extra={"group": span["segment"], "side": int(side)}))
        elif primitive == "resonator":
            # exact 时每腔按自己的臂长出种子；奇数排穿插规则写入种子
            if bridge_mode == "template" and span.get("unit") != first_unit:
                continue
            ring = span.get("ring")
            if not ring:
                continue
            end_clear = float(span.get("end_clear_um", spec.BRIDGE_END_CLEAR_RES_UM))
            ko = span["keepout"]
            keepout = (ko["x0_um"], ko["x1_um"], ko["y0_um"], ko["y1_um"])
            laid = BR.resonator_bridges(
                ring, span["trace_width_um"], span["trace_gap_um"],
                end_clear=end_clear, keepout=keepout, margin=KEEPOUT_MARGIN_UM)
            by_seg: dict[str, list] = {}
            for b in laid:
                by_seg.setdefault(b["segment"], []).append(b)
            unit = span.get("unit")
            for seg, items in by_seg.items():
                xs = [b["xc"] for b in items]
                ys = items[0]["yc"]
                pitch = items[-1].get("pitch") or (
                    xs[1] - xs[0] if len(xs) > 1 else BR.PITCH)
                k = int(seg.replace("res_run", "") or 0)
                seeds.append({
                    "segment": f"{seg}_u{unit}",
                    "unit": unit,
                    "interval": None,
                    "end_clear_um": end_clear,
                    "pitch": pitch,
                    "n": len(items),
                    "seed": {"s0_um": round(xs[0], 6), "y_um": round(ys, 6)},
                    "size_key": items[0]["key"],
                    "orientation": "x",
                    "interleave": bool(k % 2 == 1),
                    "group": f"{seg}_u{unit}",
                })
        else:
            raise ValueError(f"未知桥跨度类型 {primitive!r}")
    # 渲染端（不 import QM / lib）建桥要的尺寸：按首次使用的槽宽收紧 s。
    sizes = {}
    dropped: dict[str, str] = {}
    for sd in seeds:
        k = sd["size_key"]
        if k in sizes or k in dropped:
            continue
        if k not in size_slots:
            raise ValueError(f"桥尺寸槽 {k!r} 没有任何组件声明")
        w_, g_ = size_slots[k]
        try:
            z = BR.size_of(k, w_, g_)
        except ValueError as exc:
            dropped[k] = str(exc)
            continue
        sizes[k] = {kk: float(z[kk]) for kk in ("a", "b", "c", "d", "s")}
        sizes[k]["h"] = float(BR.AB_H)
    if dropped:
        for k, why in dropped.items():
            w_, g_ = size_slots[k]
            print(f"[bridges] 槽宽 {w_ + 2 * g_:.1f} µm 没有标准桥，"
                  f"该段不声明桥：{why}")
        seeds = [sd for sd in seeds if sd["size_key"] not in dropped]
    block = {
        "mode": "seed_duplicate_along_line",
        "layout_mode": bridge_mode,
        "pitch_um": BR.PITCH,
        "sizes": sizes,
        "seeds": seeds,
        "keepouts": keepouts,
    }
    if cache_key is not None:
        if BC.store(cache_key, block, cache_dir):
            print(f"[bridges] cache miss {cache_key[:8]} -> stored")
        elif not _CACHE_WARNED:
            _CACHE_WARNED = True
            print("[bridges] 布桥缓存写入失败，本次导出继续")
    return block


def _declared_ports(instances: list[dict], meta_of: dict) -> list[dict]:
    """组件在 ``metadata["qaotu"]["ports"]`` 里声明的端口。

    导出端只拼 ``attach = "<实例>.<pin>"``、取实例 chip、原样写数值公式；
    端口名必须非空且唯一。
    """
    out: list[dict] = []
    seen: set[str] = set()
    for inst in instances:
        name = inst.get("name")
        meta = meta_of.get(name) or {}
        for decl in meta.get("ports") or []:
            pname = str(decl.get("name") or "").strip()
            pin = str(decl.get("pin") or "").strip()
            if not pname:
                raise ValueError(f"{name}: 声明的端口缺 name")
            if not pin:
                raise ValueError(f"{name}: 端口 {pname} 缺 pin")
            if pname in seen:
                raise ValueError(f"端口名重复 {pname}")
            seen.add(pname)
            f = decl.get("formula") or {}
            try:
                formula = {
                    "x_end_um": float(f["x_end_um"]),
                    "y_um": float(f.get("y_um", 0.0)),
                    "width_um": float(f["width_um"]),
                    "gap_um": float(f["gap_um"]),
                    "orientation": int(f["orientation"]),
                }
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"{name}: 端口 {pname} 的 formula 缺数值键（{exc}）") from None
            out.append({
                "name": pname,
                "attach": f"{name}.{pin}",
                "chip": inst.get("chip"),
                "z0_ohm": float(decl.get("z0_ohm", 50.0)),
                "formula": formula,
            })
    return out


FLIP_INSET_UM = 200.0     # 与旧 export_ir 相同：顶片两端各从支节 x=±L_bus/2 内缩一个桥间距


def _chip_ground_extents_um(design, host_comp, host_decl) -> dict:
    """地面范围 = 各片几何包围盒 + BUFFER_UM；Q 片裁切由声明的 chip_plan 决定。"""
    from ..toolbox_metal.qm_tables import chip_extent_um, iterate_rows
    records = iterate_rows(design)
    have = {r["chip"] for r in records}
    missing = [chip for chip in design.chips if chip not in have]
    if missing:
        # 不回退整片 die：没有几何就没有"包围盒 + 缓冲"可言，直接报错
        raise ValueError(f"芯片 {missing} 没有任何几何记录，无法按包围盒 + 缓冲定地面范围")
    ext = {chip: [round(float(v), 4) for v in chip_extent_um(design, chip, records, False)]
           for chip in design.chips}
    plan = (host_decl or {}).get("chip_plan") or {}
    q_chips = [q for q in ("Q_chip", "Q") if q in ext]
    c = ext.get("C_chip") or ext.get("C")
    if q_chips and (host_comp is None or c is None):
        # 不静默跳过裁切：Q 片范围由 chip_plan 和 C 片地面决定，缺一样就报错
        raise ValueError("设计里没有 bus_host 或 C 片，无法按声明裁切 Q 片地面")
    if q_chips:
        if not plan:
            raise ValueError("bus_host 缺 chip_plan，无法裁切 Q 片地面")
        inset = float(plan.get("q_trim_inset_um", FLIP_INSET_UM))
        source = plan.get("q_trim_source", "L_bus")
        if source != "L_bus" or not hasattr(host_comp.options, "L_bus"):
            raise ValueError(f"chip_plan.q_trim_source {source!r} 不支持")
        lbus = _um(design, host_comp.options.L_bus)
        for q in q_chips:
            ext[q] = [round(-0.5 * lbus + inset, 4), c[1],
                      round(0.5 * lbus - inset, 4), c[3]]
    return ext


def _chips(design, host_comp, host_decl) -> dict:
    ext = _chip_ground_extents_um(design, host_comp, host_decl)
    out = {}
    for chip in design.chips:
        out[chip] = {
            "z_um": _chip_z_um(design, chip),
            "substrate_um": _substrate_um(design, chip),
            "ground_plan_um": ext[chip],
        }
    return out


# =====================================================================
# 逐点相同的实例组（v1 附加块：replica_groups）
#
# FlipUnit 十个实例的 local_contours / segments 完全一致，帧只差整数倍
# pitch。导出端证明这一点，渲染端只建模板一套，再用 DuplicateAlongLine
# 沿 +x 复制。判据严格：轮廓/段哈希、z、朝向都相同，且每个成员的帧
# 恰好等于模板 + index*pitch；不满足的实例不进组。
# =====================================================================

REPLICA_TOL_UM = 1e-6


def _replica_hash(obj) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _pos_um(inst: dict) -> tuple[float, float]:
    return (float(inst.get("pos_x_um", 0.0)),
            float(inst.get("pos_y_um", 0.0)))


def _replica_runs(items: list[dict]) -> list[list[dict]]:
    """按 +x 切成帧间距恒定的连续段。段内第 i 项 = 首项 + i*pitch。"""
    runs: list[list[dict]] = []
    run = [items[0]]
    pitch = None
    for inst in items[1:]:
        x, y = _pos_um(inst)
        if pitch is None:
            bx, by = _pos_um(run[0])
            step = (x - bx, y - by)
            # 只能沿 +x 复制；dy 必须为 0，否则渲染端的 [dx,0,0] 不成立。
            if step[0] > REPLICA_TOL_UM and abs(step[1]) <= REPLICA_TOL_UM:
                pitch = step
                run.append(inst)
            else:
                runs.append(run)
                run = [inst]
            continue
        bx, by = _pos_um(run[0])
        ex, ey = bx + len(run) * pitch[0], by + len(run) * pitch[1]
        if abs(x - ex) <= REPLICA_TOL_UM and abs(y - ey) <= REPLICA_TOL_UM:
            run.append(inst)
        else:
            runs.append(run)
            run = [inst]
            pitch = None
    runs.append(run)
    return runs


def _replica_groups(instances: list[dict],
                    decls: dict[str, dict] | None = None) -> list[dict]:
    """找出可以“建一套 + 沿 +x 复制”的实例组；只看声明的 ``replica``。"""
    buckets: dict[tuple, list[dict]] = {}
    for inst in instances:
        decl = (decls or {}).get(str(inst.get("name")))
        if decl is not None:
            if not decl.get("replica"):
                continue
        elif inst.get("kind") not in D.LEGACY_REPLICA_KINDS:
            continue
        contours = inst.get("local_contours") or []
        if not contours:
            continue
        key = (
            str(inst.get("kind")),
            str(inst.get("chip")),
            round(float(inst.get("z_um", 0.0)), 6),
            round(float(inst.get("orientation_deg", 0.0)), 6),
            _replica_hash(contours),
            _replica_hash(inst.get("segments") or []),
            _replica_hash(inst.get("metal_primitives") or []),
        )
        buckets.setdefault(key, []).append(inst)

    groups = []
    for items in buckets.values():
        if len(items) < 2:
            continue
        items = sorted(items, key=lambda i: (_pos_um(i), str(i.get("name"))))
        for run in _replica_runs(items):
            if len(run) < 2:
                continue
            base = run[0]
            dx, dy = _pos_um(run[1])
            bx, by = _pos_um(base)
            # 不四舍五入：复制件位置靠这个数与模板相加，保住浮点精度。
            pitch = [dx - bx, dy - by, 0.0]
            groups.append({
                "group": f"replica_{base.get('kind')}_{base.get('name')}",
                "kind": str(base.get("kind")),
                "chip": str(base.get("chip")),
                "template": str(base.get("name")),
                "members": [str(i.get("name")) for i in run],
                "pitch_um": pitch,
            })
    return sorted(groups, key=lambda g: (g["chip"], g["kind"], g["template"]))


def _as_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _replica_contract(data: dict) -> list[str]:
    """replica_groups 只在出现时校验；缺省走原始逐实例路径。"""
    block = data.get("replica_groups")
    if block is None:
        return []
    if not isinstance(block, list):
        return ["replica_groups 须是组列表"]
    inst = {str(i.get("name")): i for i in data.get("instances") or []}
    bad: list[str] = []
    claimed: set[str] = set()
    group_names: set[str] = set()
    for g in block:
        if not isinstance(g, dict):
            bad.append("replica_groups 组不是对象")
            continue
        gid = str(g.get("group") or "?")
        if gid in group_names:
            bad.append(f"replica {gid}: 组名重复")
        group_names.add(gid)
        template = g.get("template")
        members = g.get("members")
        if not template or str(template) not in inst:
            bad.append(f"replica {gid}: 模板 {template!r} 不在 instances")
            continue
        template = str(template)
        if not isinstance(members, list) or len(members) < 2:
            bad.append(f"replica {gid}: members 至少 2 个")
            continue
        members = [str(m) for m in members]
        if len(set(members)) != len(members):
            bad.append(f"replica {gid}: members 有重复")
        if template not in members:
            bad.append(f"replica {gid}: members 不含模板")
        if members[0] != template:
            bad.append(f"replica {gid}: template 须是 +x 排序后的第一个成员")
        overlap = claimed & set(members)
        if overlap:
            bad.append(f"replica {gid}: 成员已在其他组 {sorted(overlap)[:3]}")
        claimed |= set(members)
        pitch = g.get("pitch_um")
        if not isinstance(pitch, list) or len(pitch) != 3:
            bad.append(f"replica {gid}: pitch_um 须是 [dx,dy,dz]")
            continue
        dx, dy, dz = (_as_float(v) for v in pitch)
        if dx is None or dy is None or dz is None:
            bad.append(f"replica {gid}: pitch_um 不是数字")
            continue
        if dx <= REPLICA_TOL_UM:
            bad.append(f"replica {gid}: pitch dx 须 > 0")
        if abs(dy) > REPLICA_TOL_UM or abs(dz) > REPLICA_TOL_UM:
            bad.append(f"replica {gid}: 只沿 +x 复制，pitch dy/dz 须为 0")
        base = inst[template]
        base_hash = _replica_hash(base.get("local_contours") or [])
        seg_hash = _replica_hash(base.get("segments") or [])
        prim_hash = _replica_hash(base.get("metal_primitives") or [])
        bx, by = _pos_um(base)
        bz = _as_float(base.get("z_um", 0.0))
        bang = _as_float(base.get("orientation_deg", 0.0))
        for idx, m in enumerate(members):
            if m not in inst:
                bad.append(f"replica {gid}: 成员 {m} 不在 instances")
                continue
            mi = inst[m]
            if (str(mi.get("kind")) != str(base.get("kind"))
                    or str(mi.get("chip")) != str(base.get("chip"))):
                bad.append(f"replica {gid}: {m} 的 kind/chip 与模板不同")
            if _replica_hash(mi.get("local_contours") or []) != base_hash:
                bad.append(f"replica {gid}: {m} 的 local_contours 与模板不同")
            if _replica_hash(mi.get("segments") or []) != seg_hash:
                bad.append(f"replica {gid}: {m} 的 segments 与模板不同")
            if _replica_hash(mi.get("metal_primitives") or []) != prim_hash:
                bad.append(f"replica {gid}: {m} 的 metal_primitives 与模板不同")
            z = _as_float(mi.get("z_um", 0.0))
            ang = _as_float(mi.get("orientation_deg", 0.0))
            if z is None or bz is None or abs(z - bz) > REPLICA_TOL_UM:
                bad.append(f"replica {gid}: {m} 的 z_um 与模板不同")
            if ang is None or bang is None or abs(ang - bang) > REPLICA_TOL_UM:
                bad.append(f"replica {gid}: {m} 的 orientation_deg 与模板不同")
            ex, ey = bx + idx * dx, by + idx * dy
            mx, my = _pos_um(mi)
            if (abs(mx - ex) > REPLICA_TOL_UM
                    or abs(my - ey) > REPLICA_TOL_UM):
                bad.append(f"replica {gid}: {m} 的帧差 != {idx}*pitch")
    return bad


@lru_cache(maxsize=1)
def _default_design():
    """按 spec 组装默认阵列（export_netlist(design=None) 使用）。"""
    from ..designs.assemble import build_array
    return build_array(
        spec.UNITS, spec.PITCH,
        res_lengths=spec.RES_LENGTHS,
        coupling_lengths=spec.COUPLING_LENGTHS,
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=dict(spec.PF_OPTS),
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION,
    )


def _features(instances: list[dict], splice: dict, decls: dict[str, dict],
              design_meta: dict | None = None) -> list[dict]:
    """顶层 ``features``：按配方顺序（谐振器 → Cbit → PF）汇总。"""
    classes = {c.get("class") for c in
               ((splice.get("fillet") or {}).get("classes")
                or splice.get("fillet_feature_classes") or [])
               if isinstance(c, dict) and c.get("class")}
    order = ((design_meta or {}).get("feature_order")
             or ["resonator", "cbit", "purcell_filter"])
    out: list[dict] = []
    for recipe in order:
        for inst in instances:
            decl = decls.get(str(inst.get("name"))) or {}
            if decl.get("feature_recipe") != recipe:
                continue
            out.extend(instance_features(inst, classes, recipe))
    return out


def _declared_features(instances: list[dict], meta_of: dict) -> list[dict]:
    """组件在 ``metadata["qaotu"]["features"]`` 里声明的特征点。

    声明的是实例局部坐标 ``[local_x_um, local_y_um]``；导出端只按实例帧
    （``cpw._inst_frame`` / ``transform_points``）落到世界坐标，不认 kind。
    """
    out: list[dict] = []
    for inst in instances:
        meta = meta_of.get(inst.get("name")) or {}
        for feat in meta.get("features") or []:
            cls = feat.get("class")
            xy = feat.get("xy")
            if not cls or not isinstance(xy, (list, tuple)) or len(xy) != 2:
                raise ValueError(
                    f"{inst.get('name')}: 声明的特征点缺 class 或 xy")
            ang, ox, oy = cpw._inst_frame(inst)
            x, y = cpw.transform_points(
                [(float(xy[0]), float(xy[1]))], ang, ox, oy)[0]
            out.append({
                "class": str(cls),
                "owner": inst["name"],
                "chip": inst.get("chip", "C_chip"),
                "xy": [round(x, 6), round(y, 6)],
            })
    return out


def _len_um(v) -> float:
    """spec 里的 ``'200um'`` / ``'4.2mm'`` / 数字统一成 µm。"""
    return float(spec._to_mm(v)) * 1e3


def _anchor_keepout(ko: dict, anchor_cl: float, margin: float) -> dict:
    """把耦合禁区换成锚点口径：窗口右沿不动，宽度改成锚点 cl。

    实际构建里 ``pos_x + cl/2``（窗口右沿、臂挂点）不随 cl 变，窗口向左长。
    区间计划用这个右沿做锚点，``check_plan`` 在两端都成立。当前值等于锚点
    时原样返回，保证缓存键与默认导出逐字段一致。
    """
    cur = abs(float(ko["x1_um"]) - float(ko["x0_um"]))
    if abs(cur - anchor_cl) <= 1e-9:
        return dict(ko)
    k = dict(ko)
    right = max(float(ko["x0_um"]), float(ko["x1_um"]))
    k["x0_um"] = right - anchor_cl
    k["x1_um"] = right
    k["x_range_expanded"] = [right - anchor_cl - margin, right + margin]
    return k


def _bridges_with_plan(spans, keepouts, size_slots, mode, first_unit, contribs,
                       plan_range, plan_anchor, plan_edge_um,
                       use_cache, cache_dir) -> dict:
    """区间模式：锚点 seeds → ``bridge_plan.apply`` → 带 ``plan`` 的 bridges 块。

    默认路径不调用；只有 ``export_netlist(plan_range=...)`` 才会进来。
    """
    from ..toolbox_metal import bridge_plan as BP

    lo, hi = (float(plan_range[0]), float(plan_range[1]))
    if not lo < hi:
        raise ValueError(f"plan_range 需要 lo<hi，收到 {plan_range!r}")
    edge = (spec.BRIDGE_EDGE_CLEAR_UM if plan_edge_um is None
            else float(plan_edge_um))

    for c in contribs:
        if (any((s.get("primitive") or s.get("kind")) == "resonator"
                for s in c.bridge_spans)
                and abs(float(c.orientation_deg or 0.0)) > 1e-9):
            raise ValueError(
                f"{c.name}: 旋转 {c.orientation_deg}°，区间桥计划只支持 0°")

    units = sorted({s["unit"] for s in spans
                    if (s.get("primitive") or s.get("kind")) == "resonator"
                    and s.get("unit") is not None})
    margin = float(spec.BRIDGE_KEEPOUT_MARGIN_UM)
    anchor_by_unit = {}
    for u in units:
        if plan_anchor is not None:
            anchor_by_unit[u] = float(plan_anchor)
        else:
            vals = spec.COUPLING_LENGTHS
            anchor_by_unit[u] = _len_um(vals[u] if u < len(vals) else vals[0])
    if plan_anchor is not None:
        axis_anchor = float(plan_anchor)
    else:
        distinct = sorted({round(v, 6) for v in anchor_by_unit.values()})
        if len(distinct) > 1:
            raise ValueError(
                "v1 区间计划要求各单元共用一个锚点，请显式传 plan_anchor")
        axis_anchor = distinct[0] if distinct else _len_um(
            spec.COUPLING_LENGTHS[0])

    anchor_spans = []
    for s in spans:
        s2 = dict(s)
        if (s.get("primitive") or s.get("kind")) == "resonator":
            s2["keepout"] = _anchor_keepout(
                s["keepout"], anchor_by_unit.get(s.get("unit"), axis_anchor),
                margin)
        anchor_spans.append(s2)
    anchor_keepouts = [
        _anchor_keepout(k, anchor_by_unit.get(k.get("unit"), axis_anchor),
                        margin)
        if k.get("kind") == "coupling" else dict(k)
        for k in keepouts
    ]

    block = _resolve_bridges(anchor_spans, anchor_keepouts, size_slots, mode,
                             first_unit, use_cache=use_cache,
                             cache_dir=cache_dir)
    axes = [{"param": "L_c", "kind": "translate",
             "lo_um": round(lo, 6), "hi_um": round(hi, 6),
             "anchor_um": round(axis_anchor, 6)}]
    seeds, plan = BP.apply(block.get("seeds") or [], anchor_spans,
                           anchor_keepouts, size_slots, axes, edge)
    return {
        "mode": block.get("mode", "seed_duplicate_along_line"),
        "layout_mode": block.get("layout_mode", mode),
        "pitch_um": block.get("pitch_um", BR.PITCH),
        "sizes": block.get("sizes") or {},
        "seeds": seeds,
        "keepouts": keepouts,          # 当前设计禁区，check_plan 用它复查
        "plan": plan,
    }


def export_netlist(design=None, *, bridges: bool = True,
                   bridge_mode: str | None = None, merge_etches: bool = True,
                   use_cache: bool = True, cache_dir=None,
                   plan_range=None, plan_anchor=None,
                   plan_edge_um=None, contract_v2: bool = False,
                   native_axes=None, native_samples=None,
                   native_edge_um=None,
                   flip_primitives: bool = spec.FLIP_PRIMITIVES,
                   allow_lc: bool = False, multi_samples=None,
                   native_skip_bridges: bool = False,
                   **kwargs) -> dict:
    """从已摆好的设计序列化干净网表。不执行建模操作。

    ``design is None`` 时按 ``spec`` 组装默认阵列。``use_cache`` 只作用于
    布桥布局：同样输入直接复用 ``bridges`` 块，默认导出字节不变。
    ``plan_range=(lo, hi)`` 显式开启区间桥计划，默认不启用。
    ``contract_v2`` 或任一组件声明 ``schema >= 2`` 时启用声明路径：网表写
    ``version: 2`` 和 ``declarations`` 块；默认仍 ``version: 1``。

    ``native_axes`` / ``native_samples`` 显式开启原生扫参：样本是调用方在
    包络上预先导出的 ``{param: [(value_um, netlist), ...]}``。导出端据此
    生成图元配方（rectangle/box/arc）。默认 ``variables: {}``、无
    ``native_sweep``，输出逐字节不变。

    ``flip_primitives`` 显式开启 Flip Q 层金属图元面：``Q_pad`` /
    ``C1_2`` / ``C1_3`` / ``C1_4`` 不再写 4 行 ``local_contours``，改为
    实例级 ``metal_primitives``（circle / arc / polyline + 后倒角点）。
    默认关闭；关闭时网表逐字节不变。

    ``multi_samples`` 是同一单元多变量联合拟合的样本，形如
    ``{unit: {"params": [...], "samples": [({param: value}, netlist), ...]}}``；
    ``allow_lc=True`` 只用于显式实验：允许 ``cl_i`` 轴并写
    ``native_sweep.experimental='lc'``；默认路径仍拒绝该轴。
    """
    if design is None:
        design = _default_design()
    raw_decls = _raw_declarations(design)
    decls = {name: D.normalize(meta, name)
             for name, meta in raw_decls.items()}
    metal_recipe_of: dict[str, str] = {}
    for name, decl in decls.items():
        if (flip_primitives
                and decl.get("metal_recipe") == "flip_sectors"):
            metal_recipe_of[name] = "flip_sectors"
    v2 = _v2_requested(design, contract_v2)
    if v2:
        derrs = D.check_declarations(
            decls, strict=True, instance_names=set(design.components),
            design_meta=_design_declaration_meta(design))
        if derrs:
            raise ValueError("设备声明合同失败: " + "; ".join(derrs))
    design_meta = _design_declaration_meta(design)
    host_name, host_comp, host_decl, units, loose = _declared_components(design)
    n_units = len(units)

    def _make(name, comp, decl, unit):
        from ..toolbox_metal import frame_transform as FT
        metal_recipe = metal_recipe_of.get(name)
        tf = FT.from_meta(decl)
        if (metal_recipe and tf is not None
                and tf.representation == "keep_frame"):
            # 图元参数只能做轴对齐镜像；把旧的 keep_frame 表示换成等价的
            # frame 表示（几何相同，局部 x -> -x、帧取反），不烤多边形。
            tf = FT.FrameTransform(tf.op, tf.axis_um, "frame")
            decl = dict(decl, frame=tf.to_meta())
        c = _contribution(design, name, comp, decl, unit,
                          metal_recipe=metal_recipe)
        if tf is not None:
            # frame transform 只在导出时应用一次：贡献层的局部/世界几何
            # 同时烘焙，下游 sheets / features / ports / bridges 全部消费
            # 烘焙后的实例，渲染端不再二次镜像。
            c = FT.mirror_contribution(c, tf)
            decl = FT.mirror_decl_geometry(decl, tf)
            decls[name] = decl
        meta_of[name] = decl
        contribs.append(c)
        inst = to_instance(c, decl)
        # 构造段实例立即挂图元配方；声明式段器件直接用自己的 sheets。
        if c.declared_sheets:
            inst["sheets"] = list(c.declared_sheets)
        elif decl.get("contributor") == "segments":
            inst["sheets"] = segment_sheets(inst, decl)
        instances.append(inst)
        return c

    contribs: list = []
    instances: list[dict] = []
    meta_of: dict[str, dict] = {}
    _make(host_name, host_comp, host_decl, None)
    pf = instances[0]
    for name, comp, decl in loose:
        _make(name, comp, decl, None)
    for u in units:
        for name, comp, decl in u["members"]:
            _make(name, comp, decl, u["unit"])

    # 禁区 / 桥跨度由组件声明，导出端只做通用解析。
    keepouts = [ko for c in contribs for ko in c.keepouts]
    spans = [s for c in contribs for s in c.bridge_spans]
    size_slots: dict = {}
    for c in contribs:
        size_slots.update(c.bridge_sizes)
    mode = bridge_mode or spec.BRIDGE_MODE
    first_unit = units[0]["unit"] if units else None
    if bridges:
        if plan_range:
            bridge_block = _bridges_with_plan(
                spans, keepouts, size_slots, mode, first_unit, contribs,
                plan_range, plan_anchor, plan_edge_um,
                use_cache, cache_dir)
        else:
            bridge_block = _resolve_bridges(spans, keepouts, size_slots,
                                            mode, first_unit,
                                            use_cache=use_cache,
                                            cache_dir=cache_dir)
    else:
        bridge_block = {"mode": "seed_duplicate_along_line",
                        "layout_mode": mode, "pitch_um": BR.PITCH,
                        "seeds": [], "keepouts": keepouts}

    seed_cs = []
    for s in bridge_block.get("seeds") or []:
        seed_cs.append({
            "segment": s.get("segment") or s.get("group"),
            "seed": s.get("seed"),
            "n": s.get("n"),
            "pitch": s.get("pitch"),
        })
    flat_segments = []
    for inst in instances:
        for seg in inst.get("segments") or []:
            item = dict(seg)
            item.setdefault("name", item.get("id"))
            item.setdefault("instance", inst.get("id") or inst.get("name"))
            flat_segments.append(item)
    if not any(str(s.get("name") or s.get("id") or "").lower()
               in {"bus", "bus_pf"} for s in flat_segments):
        flat_segments.append({
            "id": "bus", "name": "bus", "role": "bus",
            "parts": [s["id"] for s in pf.get("segments") or []
                      if s["role"] == "bus"],
        })

    hygiene_block = {
        "method": "preboolean_collapse",
        "threshold_um": spec.HYGIENE_COLLAPSE_UM,
        "keep_min_edge_um": spec.HYGIENE_KEEP_EDGE_UM,
        "when": "pre_boolean",
    }
    splice = _splice(units, pf, meta_of, design_meta=design_meta,
                     keepouts=keepouts, seed_cs=seed_cs, v2=v2)
    features = (_features(instances, splice, meta_of, design_meta)
                + _declared_features(instances, meta_of))
    replica_groups = _replica_groups(instances, meta_of)
    data = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "meta": {
            "format": FORMAT,
            "version": FORMAT_VERSION,
            "n_units": n_units,
            "N": n_units,
            "units": "um",
        },
        "units": {"length": "um"},
        "variables": {},
        "instances": instances,
        "segments": flat_segments,
        "connections": _connections(instances, meta_of, host_name),
        "splice": splice,
        "features": features,
        "bridges": bridge_block,
        "ports": _declared_ports(instances, meta_of),
        "chips": _chips(design, host_comp, host_decl),
        "hygiene": hygiene_block,
        "replica_groups": replica_groups,
        "derived": {
            "n_units": n_units,
            "L_ext_um": pf.get("L_ext_um", 0.0),
            "L_bus_um": pf.get("L_bus_um", 0.0),
            "pitch_um": _um(design, spec.PITCH),
        },
    }
    if v2:
        # 声明块只在显式 v2 下出现；默认 v1 网表逐字节不变。
        data["version"] = 2
        data["meta"]["version"] = 2
        data["declarations"] = D.declaration_payload(decls)
    if merge_etches:
        data["merged_etches"] = _merge_etches_impl(instances, hygiene_block,
                                                   meta_of)
    if native_axes:
        from ..toolbox_metal import native_sweep as NS
        block_net = data
        if native_skip_bridges:
            block_net = copy.deepcopy(data)
            block_net["bridges"] = dict(block_net.get("bridges") or {})
            block_net["bridges"]["seeds"] = []
        built = NS.build_block(block_net, native_samples or {}, native_axes,
                               bridge_edge_um=native_edge_um,
                               allow_lc=allow_lc,
                               multi_samples=multi_samples)
        if native_skip_bridges:
            total = sum(int(sd.get("n") or 0)
                        for sd in (data.get("bridges") or {}).get("seeds") or []
                        if isinstance(sd, dict))
            built["seats"] = {"total": total, "unit": None}
        NS.attach(data, built)
        lc_axes = [a for a in native_axes
                   if str(a.get("kind")) == "cl" or
                   NS.LC_AXIS_RE.match(str(a.get("param") or ""))]
        if lc_axes:
            from . import feature_recompute as FR
            params = [str(a.get("param")) for a in lc_axes]
            data["native_sweep"]["lc_fillet"] = FR.lc_fillet_summaries(
                data, params)
            data["native_sweep"]["fingerprint"] = NS.fingerprint(
                data["native_sweep"])
            ferrs = FR.check_native_features(data, allow_lc=True)
            if ferrs:
                raise ValueError("实验 L_c 特征重算失败: " + "; ".join(ferrs[:8]))
    errs = check_netlist_contract(data, allow_lc=allow_lc)
    if errs:
        raise ValueError("网表合同失败: " + "; ".join(errs))
    return data


def _c01_netlist_is_object(data: dict) -> list[str]:
    return [] if isinstance(data, dict) else ["网表不是对象"]


def _c02_format(data: dict) -> list[str]:
    if data.get("format") not in FORMATS:
        return [f"缺 format={FORMAT}（旧值 qsim8-netlist 兼容）"]
    return []


def _c03_splice_present(data: dict) -> list[str]:
    return [] if "splice" in data else ["拼接声明必须与段写在同一份文件"]


def _c04_instances_present(data: dict) -> list[str]:
    if "instances" not in data or not data["instances"]:
        return ["缺段与实例"]
    return []


def _c05_connections_present(data: dict) -> list[str]:
    if "connections" not in data:
        return ["缺连接"]
    if data["connections"]:
        return []
    # 有单元成员却没有一条连接：旧路径按兼容集合，v2 按声明。
    for inst in data.get("instances") or []:
        if inst.get("kind") in D.LEGACY_CONNECTION_KINDS:
            return ["缺连接"]
    for decl in (data.get("declarations") or {}).get("instances", {}).values():
        if isinstance(decl, dict) and decl.get("connections"):
            return ["缺连接"]
    return []


def _c06_bridges_present(data: dict) -> list[str]:
    return [] if "bridges" in data else ["缺种子桥"]


def _c07_units_length(data: dict) -> list[str]:
    units = data.get("units") or {}
    if units.get("length") not in ("um", "µm"):
        return ["单位未标注为 um"]
    return []


def _c08_no_top_fillet_targets(data: dict) -> list[str]:
    if "fillet_targets" in data:
        return ["不得把绝对 fillet_targets 当作合同"]
    return []


def _c09_no_chip_fillet_targets(data: dict) -> list[str]:
    bad = []
    chips = data.get("chips") or {}
    for name, info in chips.items() if isinstance(chips, dict) else []:
        if isinstance(info, dict) and "fillet_targets" in info:
            bad.append(f"{name} 含绝对 fillet_targets")
    return bad


def _c10_no_modeling_steps(data: dict) -> list[str]:
    if "aedt_commands" in data or "modeling_steps" in data:
        return ["网表含建模步骤列表"]
    return []


def _c11_stub_and_bus_visible(data: dict) -> list[str]:
    inst = data.get("instances") or []
    segs = list(data.get("segments") or [])
    for i in inst:
        segs.extend(i.get("segments") or [])
    roles = {str(s.get("role")) for s in segs if isinstance(s, dict)}
    if {"bus", "stub"} <= roles:
        return []
    # 旧网表可能没有 role：保留历史 id 子串扫描作为兼容分支。
    ids = [s.get("id") or s.get("name") for s in segs]
    ids += [i.get("name") or i.get("id") for i in inst]
    has_stub = any("stub" in str(x) for x in ids)
    has_bus = any(str(x) in ("bus", "feed_L", "feed_M", "feed_R")
                  or str(x).startswith("feed_") for x in ids)
    return [] if (has_stub and has_bus) else ["不能只交付已并好的 bus_pf"]


def _c12_fillet_classes_declared(data: dict) -> list[str]:
    splice = data.get("splice") or {}
    classes = (splice.get("fillet_feature_classes")
               or (splice.get("fillet") or {}).get("classes"))
    return [] if classes else ["缺倒角特征类"]


def _c13_bridges_shape(data: dict) -> list[str]:
    bridges = data.get("bridges")
    if not isinstance(bridges, dict) or not (
            bridges.get("seeds") is not None or bridges.get("runs") is not None):
        if data.get("bridges") is not None:
            # 允许种子为空（-- 无桥），但结构必须是字典
            if not isinstance(bridges, dict):
                return ["桥必须以种子+座数结构表达"]
    return []


def _c14_chips_or_derived(data: dict) -> list[str]:
    return [] if (data.get("chips") or data.get("derived")) else ["缺芯片与派生参数"]


def _decl_of(data: dict, inst: dict) -> dict:
    block = data.get("declarations")
    if not isinstance(block, dict):
        return {}
    insts = block.get("instances")
    if not isinstance(insts, dict):
        return {}
    return insts.get(str(inst.get("name"))) or {}


def _c15_segment_sheets(data: dict) -> list[str]:
    bad: list[str] = []
    for inst in data.get("instances") or []:
        decl = _decl_of(data, inst)
        bad.extend(_segment_sheets_contract(
            inst, decl.get("contributor") if decl else None))
    return bad


def _c16_ports(data: dict) -> list[str]:
    return _ports_contract(data)


def _c17_feature_classes(data: dict) -> list[str]:
    return _feature_class_contract(data)


def _c18_feature_xy(data: dict) -> list[str]:
    return _feature_xy_contract(data)


def _c19_merged_etches(data: dict) -> list[str]:
    return _merged_etch_contract(data)


def _c20_replica_groups(data: dict) -> list[str]:
    return _replica_contract(data)


#: E01–E20 的实现；键必须与 ``contract_rules.EXPORT_RULES`` 的 ``id`` 一致。
EXPORT_CHECKS = {
    "E01": _c01_netlist_is_object,
    "E02": _c02_format,
    "E03": _c03_splice_present,
    "E04": _c04_instances_present,
    "E05": _c05_connections_present,
    "E06": _c06_bridges_present,
    "E07": _c07_units_length,
    "E08": _c08_no_top_fillet_targets,
    "E09": _c09_no_chip_fillet_targets,
    "E10": _c10_no_modeling_steps,
    "E11": _c11_stub_and_bus_visible,
    "E12": _c12_fillet_classes_declared,
    "E13": _c13_bridges_shape,
    "E14": _c14_chips_or_derived,
    "E15": _c15_segment_sheets,
    "E16": _c16_ports,
    "E17": _c17_feature_classes,
    "E18": _c18_feature_xy,
    "E19": _c19_merged_etches,
    "E20": _c20_replica_groups,
}


def _metal_primitives_contract(data: dict) -> list[str]:
    """实例级 ``metal_primitives`` 的形态（opt-in；默认网表没有该键）。

    只认静态数值图元（circle / arc / polyline / rectangle）；同一实例不得
    同时留下同名的金属 ``local_contours`` 行，避免重复建面。
    """
    bad: list[str] = []
    for inst in data.get("instances") or []:
        faces = inst.get("metal_primitives")
        if faces is None:
            continue
        name = str(inst.get("name") or "?")
        if not isinstance(faces, list) or not faces:
            bad.append(f"{name}: metal_primitives 须是非空列表")
            continue
        seen_rows: set[str] = set()
        metal_rows = {str(r.get("row")) for r in inst.get("local_contours") or []
                      if not r.get("subtract")}
        for k, face in enumerate(faces):
            if not isinstance(face, dict):
                bad.append(f"{name}: metal_primitives[{k}] 不是对象")
                continue
            row = str(face.get("row") or "")
            if not row:
                bad.append(f"{name}: metal_primitives[{k}] 缺 row")
            elif row in seen_rows:
                bad.append(f"{name}: metal_primitives 行 {row!r} 重复")
            else:
                seen_rows.add(row)
            if row and row in metal_rows:
                bad.append(f"{name}: {row} 同时出现在 metal_primitives 与"
                           " local_contours")
            radius = face.get("fillet_radius_um")
            if not _numlike(radius) or float(radius) < 0:
                bad.append(f"{name}/{row}: fillet_radius_um 须为非负数")
            pts = face.get("fillet_points") or []
            if not isinstance(pts, list):
                bad.append(f"{name}/{row}: fillet_points 须是列表")
            else:
                for i, p in enumerate(pts):
                    if (not isinstance(p, (list, tuple)) or len(p) != 2
                            or not all(_numlike(v) for v in p)):
                        bad.append(f"{name}/{row}: fillet_points[{i}] 须是两个数值")
            prims = face.get("primitives")
            if not isinstance(prims, list) or not prims:
                bad.append(f"{name}/{row}: primitives 须是非空列表")
                continue
            for j, prim in enumerate(prims):
                bad.extend(_metal_primitive_contract(
                    prim, f"{name}/{row}.primitives[{j}]"))
    return bad


def _numlike(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return math.isfinite(float(v))
    if isinstance(v, str):
        try:
            return math.isfinite(float(v))
        except ValueError:
            return False
    return False


def _metal_primitive_contract(prim, where: str) -> list[str]:
    if not isinstance(prim, dict):
        return [f"{where}: 图元不是对象"]
    typ = prim.get("type")
    bad: list[str] = []
    if typ == "circle":
        if not _finite2_um(prim.get("center")):
            bad.append(f"{where}: circle 缺 center")
        if not _numlike(prim.get("r")) or float(prim["r"]) <= 0:
            bad.append(f"{where}: circle.r 须为正")
    elif typ == "arc":
        if not _finite2_um(prim.get("center")):
            bad.append(f"{where}: arc 缺 center")
        for key in ("inner", "outer", "start_deg", "sweep_deg"):
            if not _numlike(prim.get(key)):
                bad.append(f"{where}: arc 缺数值 {key}")
        if (_numlike(prim.get("inner")) and _numlike(prim.get("outer"))
                and not float(prim["inner"]) < float(prim["outer"])):
            bad.append(f"{where}: arc 须 inner < outer")
    elif typ == "polyline":
        pts = prim.get("points")
        if not isinstance(pts, list) or len(pts) < 3:
            bad.append(f"{where}: polyline 至少 3 点")
        else:
            for i, p in enumerate(pts):
                if (not isinstance(p, (list, tuple)) or len(p) != 2
                        or not all(_numlike(v) for v in p)):
                    bad.append(f"{where}: polyline.points[{i}] 须是两个数值")
    elif typ == "rectangle":
        if not _finite2_um(prim.get("origin")):
            bad.append(f"{where}: rectangle 缺 origin")
        size = prim.get("size")
        if (not isinstance(size, (list, tuple)) or len(size) != 2
                or not all(_numlike(v) and float(v) > 0 for v in size)):
            bad.append(f"{where}: rectangle.size 须是两个正数")
    else:
        bad.append(f"{where}: 未知图元类型 {typ!r}")
    if "z" in prim and not _numlike(prim.get("z")):
        bad.append(f"{where}: z 须是数值")
    return bad


def _finite2_um(v) -> bool:
    return (isinstance(v, (list, tuple)) and len(v) == 2
            and all(_numlike(x) for x in v))


def check_netlist_contract(data: dict, allow_lc: bool = False) -> list[str]:
    """按机器清单跑导出合同；空列表 = 通过。

    规则 ID、失败摘要见 ``contract_rules.EXPORT_RULES``。检查实现集中在
    本模块，顺序与清单一致；新增规则必须两边同时登记，测试会对照。

    ``allow_lc`` 只作用于 ``native_sweep`` 的实验 ``cl_0`` 轴；默认仍拒绝。
    """
    if not isinstance(data, dict):
        # E01 之后的所有规则都假设 dict；提前返回避免属性错误掩盖真因。
        return _c01_netlist_is_object(data)
    bad: list[str] = []
    for rule in CR.EXPORT_RULES:
        bad.extend(EXPORT_CHECKS[rule.id](data))
    # 原生扫参不占用 E 规则号：它是 opt-in 的 N 系列合同，只在块存在时校验。
    if "native_sweep" in data:
        from ..toolbox_metal import native_sweep as NS
        from . import feature_recompute as FR
        bad.extend(NS.validate(data.get("native_sweep"), data,
                               allow_lc=allow_lc))
        # 锚点 features 必须能从实例参数重算；非锚点样本重算不得崩溃。
        bad.extend(FR.check_native_features(data, allow_lc=allow_lc))
    # Flip 金属图元面同样是 opt-in：只在任一实例带该键时校验。
    bad.extend(_metal_primitives_contract(data))
    return bad


def _segment_sheets_contract(inst: dict, contributor: str | None = None) -> list[str]:
    """实例图元配方 ``sheets`` 的基本形态；段式实例不得缺省。"""
    name = inst.get("name") or "?"
    sheets = inst.get("sheets")
    if sheets is None:
        if contributor == "segments" or (
                contributor is None
                and inst.get("kind") in D.LEGACY_SEGMENT_KINDS):
            return [f"{name}: {inst.get('kind')} 实例缺 sheets（导出端须声明图元配方）"]
        return []
    if not isinstance(sheets, list) or not sheets:
        return [f"{name}: sheets 须是非空列表"]
    bad: list[str] = []
    seen: set[str] = set()
    for k, sh in enumerate(sheets):
        if not isinstance(sh, dict):
            bad.append(f"{name}: sheets[{k}] 不是对象")
            continue
        sname = sh.get("name")
        if not sname:
            bad.append(f"{name}: sheets[{k}] 缺 name")
            continue
        if sname in seen:
            bad.append(f"{name}: sheets 名字重复 {sname}")
        seen.add(sname)
        if not isinstance(sh.get("subtract"), bool):
            bad.append(f"{name}/{sname}: subtract 须是布尔")
        segs = sh.get("segments")
        if not isinstance(segs, list) or not segs:
            bad.append(f"{name}/{sname}: 缺 segments")
            continue
        try:
            cpw.check_closed_segments(segs)
        except ValueError as exc:
            bad.append(f"{name}/{sname}: {exc}")
    return bad


def _ports_contract(data: dict) -> list[str]:
    """端口声明：名字/挂接非空且唯一；formula 为数值键、orientation ∈ {-1, 1}。

    旧的表达式字符串（如 ``"w"``、``"-(L_bus/2 + L_ext)"``）一律拒绝，
    渲染端只解析数值。
    """
    ports = data.get("ports")
    if not ports:
        return ["缺端口"]
    bad: list[str] = []
    seen: set[str] = set()
    for p in ports:
        if not isinstance(p, dict):
            bad.append("端口不是对象")
            continue
        name = str(p.get("name") or "").strip()
        if not name:
            bad.append("端口缺 name")
        elif name in seen:
            bad.append(f"端口名重复 {name}")
        seen.add(name)
        if not str(p.get("attach") or "").strip():
            bad.append(f"端口 {name or '?'} 缺 attach")
        f = p.get("formula")
        if not isinstance(f, dict):
            bad.append(f"端口 {name or '?'} 缺 formula")
            continue
        for key in ("x_end_um", "y_um", "width_um", "gap_um", "orientation"):
            if key not in f:
                bad.append(f"端口 {name or '?'}: formula 缺 {key}")
        for key in ("x_end_um", "y_um", "width_um", "gap_um"):
            v = f.get(key)
            if (isinstance(v, bool) or not isinstance(v, (int, float))
                    or not math.isfinite(float(v))):
                bad.append(f"端口 {name or '?'}: formula.{key} 须为数值")
        if f.get("orientation") not in (-1, 1):
            bad.append(f"端口 {name or '?'}: formula.orientation 须为 -1 或 1")
    return bad


def _finite2(xy) -> bool:
    if not isinstance(xy, (list, tuple)) or len(xy) != 2:
        return False
    try:
        return all(math.isfinite(float(v)) for v in xy)
    except (TypeError, ValueError):
        return False


def _declared_fillet_classes(data: dict) -> set:
    splice = data.get("splice") or {}
    return {c.get("class") for c in
            ((splice.get("fillet") or {}).get("classes")
             or splice.get("fillet_feature_classes") or [])
            if isinstance(c, dict)}


def _feature_class_contract(data: dict) -> list[str]:
    """E17：声明了倒角特征类就必须有目标，且每个 class 已声明。"""
    classes = _declared_fillet_classes(data)
    feats = data.get("features")
    if classes and not feats:
        return [f"缺少 features（已声明 {len(classes)} 个倒角特征类）"]
    if feats is None:
        return []
    if not isinstance(feats, list):
        return ["features 须是列表"]
    bad: list[str] = []
    for k, f in enumerate(feats):
        if not isinstance(f, dict):
            bad.append(f"features[{k}] 不是对象")
            continue
        cls = f.get("class")
        if not cls:
            bad.append(f"features[{k}] 缺 class")
        elif cls not in classes:
            bad.append(f"features[{k}]: class {cls!r} 不在 splice.fillet.classes")
    return bad


def _feature_xy_contract(data: dict) -> list[str]:
    """E18：特征点坐标是两个有限数，chip 非空。"""
    feats = data.get("features")
    if not isinstance(feats, list):
        return []
    bad: list[str] = []
    for k, f in enumerate(feats):
        if not isinstance(f, dict):
            continue
        if not _finite2(f.get("xy")):
            bad.append(f"features[{k}]: xy 须是两个有限数值")
        if not f.get("chip"):
            bad.append(f"features[{k}] 缺 chip")
    return bad


def _merged_etch_contract(data: dict) -> list[str]:
    """merged_etches 只在出现时校验；v1 可缺省（原始路径）。"""
    block = data.get("merged_etches")
    if block is None:
        return []
    groups = block.get("groups") if isinstance(block, dict) else block
    if not isinstance(groups, list):
        return ["merged_etches 须是组列表或含 groups 的对象"]
    # 该组实际拥有的轮廓负片名（与 construct_sheets 同一命名）。
    expected: dict[str, set[str]] = {}
    for inst in data.get("instances") or []:
        gid = inst.get("etch_group")
        if not gid:
            continue
        for row in inst.get("local_contours") or []:
            if not row.get("subtract"):
                continue
            lrs = row.get("local_rings") or []
            for k in range(len(lrs)):
                suffix = "" if len(lrs) == 1 else f"_{k}"
                expected.setdefault(gid, set()).add(
                    f"{row['row']}_{inst['name']}{suffix}")
    bad = []
    for g in groups:
        if not isinstance(g, dict):
            bad.append("merged_etches 组不是对象")
            continue
        gid = g.get("group") or "?"
        status = g.get("status")
        if status not in ("ok", "fallback"):
            bad.append(f"{gid}: status 须为 ok/fallback")
        if not g.get("chip"):
            bad.append(f"{gid}: 缺 chip")
        if status == "ok" and not g.get("merged_surfaces"):
            bad.append(f"{gid}: ok 组缺 merged_surfaces")
        if status == "ok" and not g.get("provenance"):
            bad.append(f"{gid}: ok 组缺 provenance")
        prov = set(g.get("provenance") or [])
        exp = expected.get(gid, set())
        if exp and prov != exp:
            missing = sorted(exp - prov)[:3]
            extra = sorted(prov - exp)[:3]
            bad.append(f"{gid}: provenance 未恰好覆盖轮廓负片 "
                       f"(missing={missing}, extra={extra})")
        overlap = prov & set(g.get("raw_parts") or [])
        if overlap:
            bad.append(f"{gid}: raw_parts 与 provenance 重叠 {sorted(overlap)[:3]}")
        for surf in g.get("merged_surfaces") or []:
            if not (surf.get("exterior") or []):
                bad.append(f"{gid}: merged_surface 缺 exterior")
                break
    return bad
