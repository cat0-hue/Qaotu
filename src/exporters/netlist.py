# -*- coding: utf-8 -*-
"""干净整芯片网表：只序列化，不建模。

把已摆好的源设计翻译成一份自包含网表（段、连接、拼接声明、
种子桥、倒角特征类、端口公式、芯片计划）。唯一的 Shapely 运算是
P1 ``merge_etches``：把已经序列化、已离散的轮廓负片做一次精确
``unary_union``，结果单独写在 ``merged_etches`` 附加块；不预倒角，
不靠 simplify/buffer 改源轮廓。段（SegmentLoop）原生弧负片不参与合并。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from functools import lru_cache
from typing import Any

from shapely.geometry import Polygon
from shapely.ops import unary_union

from .. import spec
from ..toolbox_metal import bridges as BR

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
#   * 把弧按点的角度回采样，到点的最大偏差 <= ARC_GATE_DEV_UM；
#   * 整环面积变化、重建多边形与原多边形的对称差面积都 <= ARC_GATE_AREA_REL；
#   * Hausdorff 距离 <= ARC_GATE_HAUS_UM；
#   * 段数至少减半（ARC_MIN_REDUCTION）。
# 任何一段失败，整环不写；渲染端没有 `arc_segments` 时走原密折线。
# =====================================================================

ARC_FIT_TOL_UM = 0.005        # 内部拟合接受阈值；比 0.05 门禁更严，给面积留余量
ARC_GATE_DEV_UM = 0.05
ARC_GATE_AREA_REL = 1e-4      # 0.01%
ARC_GATE_HAUS_UM = 0.05
ARC_MIN_REDUCTION = 2.0       # 至少减半，否则不写（Cbit 焊盘约 2.07x）
ARC_RECON_STEP_UM = 0.02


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


def _arc_ring_passes(body, segs, maxdev):
    if maxdev > ARC_GATE_DEV_UM:
        return False
    if len(segs) * ARC_MIN_REDUCTION > len(body):
        return False
    orig = Polygon(body)
    recon = Polygon(_segments_to_points(segs))
    if not orig.is_valid or not recon.is_valid or orig.area <= 0:
        return False
    area_rel = abs(recon.area - orig.area) / orig.area
    sym_rel = orig.symmetric_difference(recon).area / orig.area
    if area_rel > ARC_GATE_AREA_REL or sym_rel > ARC_GATE_AREA_REL:
        return False
    return orig.hausdorff_distance(recon) <= ARC_GATE_HAUS_UM


def _hygienic_metal_ring(ring):
    """与渲染端同一份卫生算法处理金属环；失败返回 None（该环不拟合）。"""
    try:
        return _hygienic_rings([ring], float(spec.HYGIENE_COLLAPSE_UM),
                               float(spec.HYGIENE_KEEP_EDGE_UM))[0]
    except ValueError:
        return None


def _fit_ring_arcs(ring):
    """整环弧拟合（在卫生后的点列上）；任一段或门禁失败返回 None。"""
    body = _ring_body(ring)
    fitted = _fit_ring_segments(body)
    if not fitted:
        return None
    segs, maxdev = fitted
    # 渲染端靠 close_surface 补最后一段直线；至少留一条直线才能安全收口。
    if not any(seg["kind"] == "line" for seg in segs):
        return None
    if not _arc_ring_passes(body, segs, maxdev):
        return None
    return segs


# 只给“近圆”合并面写弧：段数超过这个值的合并面通常与相邻切片共边，
# 弧的微小偏差会让边界不再严格重合，--keep-etch 的 etch 合组 Unite 会失败。
# C 片的合并面与 cut_uN_res 共边 31.6 µm，Q 片的近圆面不与他物相接。
MERGED_ARC_MAX_SEGMENTS = 8


def _fit_small_ring(ring):
    """拟合后段数足够少的环才返回弧段，否则 None（保留折线）。"""
    segs = _fit_ring_arcs(ring)
    if not segs or len(segs) > MERGED_ARC_MAX_SEGMENTS:
        return None
    return segs


def _fit_surface_arcs(surfaces):
    """给合并面的外环/孔拟合弧段；整环失败或段数过多不写，点列不动。

    与 ``local_rings`` 同 schema：``arc_segments`` 对应外环，``hole_arc_segments``
    与 ``holes`` 逐项对齐，没有弧的孔为 None。只接受近圆面（段数
    ≤ MERGED_ARC_MAX_SEGMENTS）：多段合并面与相邻切片共边，弧偏差会破坏
    严格重合，导致 --keep-etch 的 etch 合组 Unite 失败。
    """
    for surf in surfaces:
        extr = _fit_small_ring(surf.get("exterior") or [])
        if extr:
            surf["arc_segments"] = extr
        holes = surf.get("holes") or []
        if holes:
            hole_arcs = [_fit_small_ring(h) for h in holes]
            if any(hole_arcs):
                surf["hole_arc_segments"] = hole_arcs
    return surfaces


def _row_comp(design, row):
    return design._components.get(int(row["component"]))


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


def _resonator_instance(design, i: int) -> dict:
    name = f"u{i}_res"
    res = design.components[name]
    ox = _um(design, res.options.pos_x)
    oy = _um(design, res.options.pos_y)
    ang = _orient_deg(res)
    cl = _um(design, res.options.coupling_length)
    arm = _um(design, res.options.arm_length)
    n_arms = int(float(res.options.n_arms))
    pitch = _um(design, res.options.pitch)
    fillet = _um(design, res.options.fillet) if "fillet" in res.options else _um(
        design, spec.TURN_FILLET)
    first_gap = (_um(design, res.options.first_turn_gap)
                 if "first_turn_gap" in res.options
                 else _um(design, spec.FIRST_TURN_GAP))
    last_extra = (_um(design, res.options.last_arm_extra)
                  if "last_arm_extra" in res.options
                  else _um(design, spec.RES_END_EXTENSION))
    w = _um(design, res.options.trace_width)
    g = _um(design, res.options.trace_gap)
    bw = _um(design, res.options.bus_width)
    bg = _um(design, res.options.bus_gap)
    # 局部 µm（源层几何，已含 25 µm 转弯半径政策）
    y_top = -0.5 * bw
    yc = y_top - bg - 0.5 * w
    x0, x1 = -0.5 * cl, +0.5 * cl
    xl = x1 - arm
    segments = [{
        "id": "coupling",
        "kind": "straight",
        "role": "coupling",
        "x0_local_um": x0, "x1_local_um": x1, "y_local_um": yc,
        "width_um": w, "gap_um": g,
        # 耦合段承载 23° 尖角与短接端：按特征判，不整段排除
        "already_radiused": False,
    }]
    cur_x = x1
    for k in range(1, n_arms + 1):
        y = yc - (first_gap + (k - 1) * pitch)
        x_start, x_end = cur_x, (xl if k % 2 == 1 else x1)
        if k == n_arms and last_extra:
            # 末段在臂远端再延长 last_arm_extra（方向沿当前臂）
            sign = 1.0 if x_end >= x_start else -1.0
            # 与源一致：先走到臂端，再沿最后一段方向延长
            x_end = x_end + (1.0 if (xl if k % 2 == 1 else x1) >= cur_x else -1.0) * 0
            # last extra is applied after the last arm point, along last segment dir
            direction = 1.0 if x_end - x_start >= 0 else -1.0
            # In hanger: last points go to cur_x after append, then extra along last dir
            # last dir is from (cur_x_before_update, y) to (new cur_x, y)
            direction = 1.0 if (xl if k % 2 == 1 else x1) - cur_x >= 0 else -1.0
            x_end = (xl if k % 2 == 1 else x1) + direction * last_extra
        segments.append({
            "id": f"res_run{k - 1}",
            "kind": "straight",
            "role": "arm",
            "index": k - 1,
            "x0_local_um": cur_x,
            "x1_local_um": x_end,
            "y_local_um": y,
            "width_um": w, "gap_um": g,
            "already_radiused": ["turn_fillet_25um"],
        })
        cur_x = xl if k % 2 == 1 else x1
    return {
        "name": name,
        "kind": "meander_hanger",
        "object_name": f"trace_u{i}_res",
        "chip": str(res.options.chip),
        "layer": "C",
        "z_um": _chip_z_um(design, str(res.options.chip)),
        "pos_x_um": ox,
        "pos_y_um": oy,
        "orientation_deg": ang,
        "coupling_length_um": cl,
        "arm_length_um": arm,
        "n_arms": n_arms,
        "pitch_um": pitch,
        "fillet_um": fillet,
        "first_turn_gap_um": first_gap,
        "last_arm_extra_um": last_extra,
        "trace_width_um": w,
        "trace_gap_um": g,
        "bus_width_um": bw,
        "bus_gap_um": bg,
        # 渲染端构造缝/端头需要的拓扑开关（源层 MeanderHanger 选项原样搬过来）
        "termination": str(res.options.get("termination", "open")),
        "ground_short": _truthy(res.options.get("ground_short", True)),
        "pin_overlap_um": _opt_um(design, res, "pin_overlap", 0.0) or 0.0,
        "mirror": _truthy(res.options.get("mirror", False)),
        # 按特征：只有 25 µm 转弯本身已带圆角
        "already_radiused": ["turn_fillet_25um"],
        "segments": segments,
    }


def _truthy(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "yes", "on"}
    return bool(v)


def _pf_instance(design) -> dict:
    pf = design.components["pf"]
    Lb = _um(design, pf.options.L_bus)
    Le = _um(design, pf.options.L_ext)
    w = _um(design, pf.options.w)
    gb = _um(design, pf.options.gap_bus)
    ws = _um(design, pf.options.w_stub)
    gs = _um(design, pf.options.gap_stub)
    d = _um(design, pf.options.d)
    R = _um(design, pf.options.R)
    n = int(pf.options.n_stubs)
    off = _opt_um(design, pf, "stub_offset", 0.0) or 0.0
    L1 = _um(design, pf.options.L1)
    L2 = _um(design, pf.options.L2) if "L2" in pf.options else L1
    L3 = _um(design, pf.options.L3) if "L3" in pf.options else L1
    L4 = _um(design, pf.options.L4) if "L4" in pf.options else L2
    from ..qlibrary.purcell_filter import stub_layout
    lay = stub_layout(Lb, L1, L2, L3, L4, off, n)
    xj1, xj2 = -0.5 * Lb, 0.5 * Lb
    xl, xr = xj1 - Le, xj2 + Le
    segments = [
        {"id": "feed_L", "kind": "straight", "role": "bus",
         "x0_um": xl, "x1_um": xj1, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
        {"id": "feed_M", "kind": "straight", "role": "bus",
         "x0_um": xj1, "x1_um": xj2, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
        {"id": "feed_R", "kind": "straight", "role": "bus",
         "x0_um": xj2, "x1_um": xr, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
    ]
    for i, (xj, side, sy, length) in enumerate(lay):
        segments.append({
            "id": f"stub{i + 1}",
            "kind": "stub",
            "role": "stub",
            "xj_um": xj,
            "length_um": length,
            "side": int(side),
            "sy": int(sy),
            "d_um": d,
            "R_um": R,
            "width_um": ws,
            "gap_um": gs,
            "butt_join": "bus_edge",
            "already_radiused": ["pf_stub_R"],  # 支节自身 R
        })
    return {
        "name": "pf",
        "kind": "purcell_filter",
        "object_name": "pf",
        "chip": str(pf.options.chip),
        "layer": "C",
        "z_um": _chip_z_um(design, str(pf.options.chip)),
        "pos_x_um": _opt_um(design, pf, "pos_x", 0.0) or 0.0,
        "pos_y_um": _opt_um(design, pf, "pos_y", 0.0) or 0.0,
        "orientation_deg": _orient_deg(pf),
        "L_bus_um": Lb,
        "L_ext_um": Le,
        "w_um": w,
        "gap_bus_um": gb,
        "w_stub_um": ws,
        "gap_stub_um": gs,
        "d_um": d,
        "R_um": R,
        "n_stubs": n,
        "stub_offset_um": off,
        "L1_um": L1, "L2_um": L2, "L3_um": L3, "L4_um": L4,
        "already_radiused": ["pf_stub_R"],
        "segments": segments,
    }


def _polygon_instance(design, name: str, kind: str, already_radiused) -> dict:
    comp = design.components[name]
    ox = _um(design, comp.options.pos_x)
    oy = _um(design, comp.options.pos_y)
    ang = _orient_deg(comp)
    chip = str(comp.options.chip)
    contours = []
    table = comp.qgeometry_table("poly")
    for _, row in table.iterrows():
        is_metal = not bool(row["subtract"])
        local_rings = []
        for ringinfo in _rings_um(row.geometry):
            lr = {
                "exterior": _world_to_local_ring(ringinfo["exterior"], ox, oy, ang),
                "holes": [_world_to_local_ring(h, ox, oy, ang) for h in ringinfo["holes"]],
            }
            if is_metal:
                # 只给金属轮廓写弧段；负片与合并负片走原路径。
                # 在卫生后的点列上拟合，渲染端实际建的就是这份几何。
                ext_clean = _hygienic_metal_ring(lr["exterior"])
                ext_arcs = _fit_ring_arcs(ext_clean) if ext_clean else None
                if ext_arcs:
                    lr["arc_segments"] = ext_arcs
                if lr["holes"]:
                    hole_arcs = []
                    for h in lr["holes"]:
                        hclean = _hygienic_metal_ring(h)
                        hole_arcs.append(_fit_ring_arcs(hclean) if hclean else None)
                    if any(hole_arcs):
                        # 与 holes 逐项对齐；没有弧的孔为 None，渲染端回落点列。
                        lr["hole_arc_segments"] = hole_arcs
            local_rings.append(lr)
        contours.append({
            "row": str(row["name"]),
            "subtract": bool(row["subtract"]),
            "local_rings": local_rings,
        })
    inst = {
        "name": name,
        "kind": kind,
        "chip": chip,
        "layer": "Q" if "Q" in chip or "Flip" in chip or kind in ("flip_unit", "qubit_moat") else "C",
        "z_um": _chip_z_um(design, chip),
        "pos_x_um": ox,
        "pos_y_um": oy,
        "orientation_deg": ang,
        "already_radiused": already_radiused,
        "local_contours": contours,
        "segments": [],
    }
    if kind == "cbit":
        inst["object_name"] = f"pad_{name}" if False else name
        inst["neck_fillet_um"] = _opt_um(design, comp, "neck_fillet")
        # 渲染端算 Cbit 脖子–圆盘缝 C/D 角（特征类 cbit_gap_CD）用的参数
        for key in ("r_pad", "feed_width", "gap"):
            inst[f"{key}_um"] = _opt_um(design, comp, key)
    return inst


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


def _v1_compat_etch_data(inst: dict) -> tuple[str, list, list[str]]:
    """P1 过渡：把实例映射到合并组，并列出该实例的 segment 原生弧负片名。

    这是本文件唯一按 chip/layer/name 决定分组的地方；P5 用 Part 声明的
    ``etch_group`` 替换后删除。Q 层按单元一组，其余按芯片一组。
    """
    chip = str(inst.get("chip"))
    z = float(inst.get("z_um", 0.0))
    m = re.search(r"u(\d+)_", str(inst.get("name")))
    unit = int(m.group(1)) if m else None
    if str(inst.get("layer")) == "Q" and unit is not None:
        # 组名带 ``_u<unit>_``：--keep-etch 的旧合组按 ``_uN_`` 认单元，
        # 合并面沿用它才能仍旧得到 C 一张、每单元一张（对象数 58/1771）。
        group, key = f"etch_{chip}_u{unit}", [chip, z, "unit", unit]
    else:
        group, key = f"etch_{chip}", [chip, z, "chip", None]
    kind = inst.get("kind")
    raw: list[str] = []
    if kind == "purcell_filter":
        raw.append(f"gap_bus_{inst['name']}")
        raw += [f"gap_{s['id']}_{inst['name']}"
                for s in inst.get("segments") or [] if s.get("role") == "stub"]
    elif kind == "meander_hanger":
        raw.append(f"cut_{inst['name']}")
    return group, key, raw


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


def merge_etches(instances: list[dict], hygiene: dict | None = None) -> list[dict]:
    """把 local_contours 的 subtract 负片按组做精确 Shapely union。

    只合并已离散的 ``local_rings``；renderer 的 segment 原生弧负片不在
    这里，保持 raw。任一环非法/union 失败 → 该组 ``status="fallback"``、
    ``merged_surfaces=[]``，渲染端整组回退原始路径。
    """
    hyg = hygiene or {}
    thr = float(hyg.get("threshold_um", spec.HYGIENE_COLLAPSE_UM))
    keep = float(hyg.get("keep_min_edge_um", spec.HYGIENE_KEEP_EDGE_UM))
    buckets: dict[str, dict] = {}

    for inst in instances:
        group, key, raw_names = _v1_compat_etch_data(inst)
        frame = (float(inst.get("orientation_deg", 0.0)),
                 float(inst.get("pos_x_um", 0.0)),
                 float(inst.get("pos_y_um", 0.0)))
        b = buckets.setdefault(group, {
            "group": group, "key": key, "chip": str(inst.get("chip")),
            "z_um": float(inst.get("z_um", 0.0)),
            "polys": [], "provenance": [], "raw_parts": [],
            "raw_points": 0, "raw_n": 0, "error": None,
        })
        b["raw_parts"].extend(raw_names)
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
                merged = _fit_surface_arcs(_geometry_rings(union))
                if not merged:
                    status = "fallback"
                merged_points = sum(
                    len(s["exterior"]) + sum(len(h) for h in s["holes"]) for s in merged)
        groups.append({
            "group": b["group"],
            "key": b["key"],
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


def _connections(design, n_units: int) -> list[dict]:
    out = []
    for i in range(n_units):
        out.append({
            "from": f"u{i}_res.end",
            "to": f"u{i}_cbit.feed",
            "rule": "centerline_align",
        })
        out.append({
            "from": f"u{i}_res.coupling",
            "to": "pf.bus",
            "rule": "coupled_not_united",
            "gap_from": "bus",
        })
    return out


def _splice(design, n_units: int, pf: dict,
             keepouts=None, seed_cs=None) -> dict:
    stub_ids = [s["id"] for s in pf["segments"] if s["role"] == "stub"]
    bus_ids = [s["id"] for s in pf["segments"] if s["role"] == "bus"]
    n_stubs = pf["n_stubs"]
    members = stub_ids + ["bus", "ground_C_chip"]
    fillet_classes = [
        {"class": "res_shorted_end_ground", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "unit", "count_per": 2},
        {"class": "cbit_gap_CD", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "unit", "count_per": 2},
        {"class": "tip_23deg", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "unit", "count_per": 1},
        {"class": "stub_tip_ground", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "stub", "count_per": 2},
        {"class": "stub_base_gap_CD", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "stub", "count_per": 2},
        # 用户 11-24 决定：PF T 结 A/B 金属角也倒 1.5 µm，在 AEDT 里 unite 后沿边倒，
        # 导出端不预倒；点位 (xj ± w_stub/2, sy·w/2) 由渲染端从段参数算。
        {"class": "pf_metal_AB", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "stub", "count_per": 2,
         "method": "aedt_feature_edge"},
    ]
    pending = []
    return {
        "merge_groups": [
            {
                "name": "pf_metal",
                "description": "stub → bus → ground",
                "pairwise_unite": True,
                "members": members,
                "order": members,
            },
            {
                "name": "res_short_ground",
                "description": "谐振器耦合段近端与地共边（短路端）→ 与地 unite",
                "pairwise_unite": True,
                "members": [f"u{i}_res" for i in range(n_units)] + ["ground_C_chip"],
                "order": [f"u{i}_res" for i in range(n_units)] + ["ground_C_chip"],
            },
            {
                "name": "cbit_pad_ground",
                "description": "Cbit 焊盘经颈部接谐振器末端（与旧 JSON unite_with=ground_C_chip 一致）→ 与地 unite",
                "pairwise_unite": True,
                "members": [f"u{i}_cbit.pad" for i in range(n_units)] + ["ground_C_chip"],
                "order": [f"u{i}_cbit.pad" for i in range(n_units)] + ["ground_C_chip"],
            },
            {
                "name": "q_layer",
                "unite_with": None,
                "note": "Q 层金属不与地 unite",
            },
        ],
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


def _keepouts(design, n_units: int) -> list[dict]:
    out = []
    for i in range(n_units):
        res = design.components[f"u{i}_res"]
        px = _um(design, res.options.pos_x)
        cl = _um(design, res.options.coupling_length)
        wtr = _um(design, res.options.trace_width)
        wbs = _um(design, res.options.bus_width)
        gbs = _um(design, res.options.bus_gap)
        yc = -(0.5 * wbs + 0.5 * gbs + 0.5 * wtr)
        x0, x1 = px - 0.5 * cl, px + 0.5 * cl
        y0, y1 = yc - 0.5 * wtr - gbs, 0.5 * wbs + gbs
        out.append({
            "kind": "coupling",
            "unit": i,
            "x0_um": x0,
            "x1_um": x1,
            "y0_um": y0,
            "y1_um": y1,
            "margin_um": KEEPOUT_MARGIN_UM,
            "x_range_expanded": [x0 - KEEPOUT_MARGIN_UM, x1 + KEEPOUT_MARGIN_UM],
        })
    return out


def _trace_ring_um(design, comp_name: str):
    for _, row in design.qgeometry.tables["poly"].iterrows():
        c = _row_comp(design, row)
        if (c is not None and c.name == comp_name
                and str(row["name"]) == "trace" and not bool(row["subtract"])):
            return [(float(x) * 1e3, float(y) * 1e3)
                    for x, y in row.geometry.exterior.coords]
    return None


def _bridge_seeds(design, n_units: int, pf: dict, keepouts: list[dict],
                  bridge_mode: str) -> dict:
    key_bus = BR.pick_size(pf["w_um"] + 2 * pf["gap_bus_um"])
    key_stub = BR.pick_size(pf["w_stub_um"] + 2 * pf["gap_stub_um"])
    seeds = []
    # 总线：整段按固定 pitch 排座（与现行布桥 ``bridge_layout`` 同一网格），
    # 再剔除落在耦合禁区（含 margin）里的座；剩下的连续座按自由区间分组，
    # 每组一颗种子 + 座数（DuplicateAlongLine 等距复制）。不重新均分，
    # 以免座数和位置与现行交付不一致。
    bus_keep = [(k["x_range_expanded"][0], k["x_range_expanded"][1]) for k in keepouts]
    for seg in pf["segments"]:
        if seg["role"] != "bus":
            continue
        lo, hi = sorted((seg["x0_um"], seg["x1_um"]))
        grid, pitch = BR.spread(lo, hi)
        free = _cut_intervals(lo, hi, bus_keep)
        for iv in free:
            xs = [x for x in grid
                  if iv[0] <= x <= iv[1]
                  and not any(a <= x <= b for a, b in bus_keep)]
            seeds.append({
                "segment": seg["id"],
                "group": seg["id"],
                "interval": [round(iv[0], 6), round(iv[1], 6)],
                "end_clear_um": 0.0,
                "pitch": pitch,
                "n": len(xs),
                "seed": {"s0_um": round(xs[0], 6), "y_um": 0.0} if xs else None,
                "size_key": key_bus,
                "orientation": "x",
                "grid": "segment_fixed_pitch",
            })
    # 支节水平段：区间按从小到大排（左侧支节 x 递减，原先直接传反向区间会得 0 座）
    d, R = pf["d_um"], pf["R_um"]
    for seg in pf["segments"]:
        if seg["role"] != "stub":
            continue
        length = seg["length_um"]
        s_ctr = length - (d - min(R, d)) - 0.5 * math.pi * min(R, d)
        xj, side, sy = seg["xj_um"], seg["side"], seg["sy"]
        x0 = xj + side * min(R, d)
        x1 = xj + side * (min(R, d) + s_ctr)
        yc = d if sy > 0 else -d
        seeds.append(_seed_from_spread(
            seg["id"], tuple(sorted((x0, x1))), key_stub, yc=yc,
            extra={"group": seg["id"], "side": int(side)}))

    # 谐振器：exact 时每腔按自己的臂长出种子；奇数排穿插规则写入种子
    end_clear = spec.BRIDGE_END_CLEAR_RES_UM
    for i in range(n_units):
        if bridge_mode == "template" and i != 0:
            continue
        res = design.components[f"u{i}_res"]
        ring = _trace_ring_um(design, f"u{i}_res")
        if not ring:
            continue
        ko = keepouts[i]
        keepout = (ko["x0_um"], ko["x1_um"], ko["y0_um"], ko["y1_um"])
        w = _um(design, res.options.trace_width)
        g = _um(design, res.options.trace_gap)
        laid = BR.resonator_bridges(
            ring, w, g, end_clear=end_clear, keepout=keepout,
            margin=KEEPOUT_MARGIN_UM)
        by_seg: dict[str, list] = {}
        for b in laid:
            by_seg.setdefault(b["segment"], []).append(b)
        for seg, items in by_seg.items():
            xs = [b["xc"] for b in items]
            ys = items[0]["yc"]
            pitch = items[-1].get("pitch") or (xs[1] - xs[0] if len(xs) > 1 else BR.PITCH)
            k = int(seg.replace("res_run", "") or 0)
            seeds.append({
                "segment": f"{seg}_u{i}",
                "unit": i,
                "interval": None,
                "end_clear_um": end_clear,
                "pitch": pitch,
                "n": len(items),
                "seed": {"s0_um": round(xs[0], 6), "y_um": round(ys, 6)},
                "size_key": items[0]["key"],
                "orientation": "x",
                "interleave": bool(k % 2 == 1),
                "group": f"{seg}_u{i}",
            })
    # 渲染端（不 import QM / lib）建桥要的尺寸：按首次使用的槽宽收紧 s
    sizes = {}
    slot_of = {key_bus: (pf["w_um"], pf["gap_bus_um"]),
               key_stub: (pf["w_stub_um"], pf["gap_stub_um"])}
    for sd in seeds:
        k = sd["size_key"]
        if k in sizes:
            continue
        w_, g_ = slot_of.get(k, (pf["w_um"], pf["gap_bus_um"]))
        z = BR.size_of(k, w_, g_)
        sizes[k] = {kk: float(z[kk]) for kk in ("a", "b", "c", "d", "s")}
        sizes[k]["h"] = float(BR.AB_H)
    return {
        "mode": "seed_duplicate_along_line",
        "layout_mode": bridge_mode,
        "pitch_um": BR.PITCH,
        "sizes": sizes,
        "seeds": seeds,
        "keepouts": keepouts,
    }


def _ports(design, pf: dict) -> list[dict]:
    out = []
    chip = pf["chip"]
    for comp, tag, z0 in spec.PORT_PINS:
        sign = -1 if tag == "p1" else +1
        formula = {
            "x_end": ("-(L_bus/2 + L_ext)" if sign < 0 else "+(L_bus/2 + L_ext)"),
            "y": 0,
            "width": "w",
            "gap": "gap_bus",
            "orientation": sign,
        }
        out.append({
            "name": f"Port_{comp}_{tag}",
            "attach": f"{comp}.{tag}",
            "chip": chip,
            "z0_ohm": float(z0),
            "formula": formula,
        })
    return out


FLIP_INSET_UM = 200.0     # 与旧 export_ir 相同：顶片两端各从支节 x=±L_bus/2 内缩一个桥间距


def _chip_ground_extents_um(design) -> dict:
    """地面范围 = 旧 export_ir 的算法（复刻，不是整片 die）：
    各片几何包围盒 + BUFFER_UM（qm_tables.chip_extent_um, use_die=False）；
    Q 片（Flip 层）再按旧规则裁切：x = ±(L_bus/2 − 200 µm)，y 与 C 片地面同宽。"""
    from ..toolbox_metal.qm_tables import chip_extent_um, iterate_rows
    records = iterate_rows(design)
    have = {r["chip"] for r in records}
    missing = [chip for chip in design.chips if chip not in have]
    if missing:
        # 不回退整片 die：没有几何就没有"包围盒 + 缓冲"可言，直接报错
        raise ValueError(f"芯片 {missing} 没有任何几何记录，无法按包围盒 + 缓冲定地面范围")
    ext = {chip: [round(float(v), 4) for v in chip_extent_um(design, chip, records, False)]
           for chip in design.chips}
    try:
        pf = design.components["pf"]
    except Exception:                                       # noqa: BLE001
        pf = None
    q_chips = [q for q in ("Q_chip", "Q") if q in ext]
    c = ext.get("C_chip") or ext.get("C")
    if q_chips and (pf is None or c is None):
        # 不静默跳过裁切：Q 片范围由 L_bus 和 C 片地面决定，缺一样就报错
        raise ValueError("设计里没有 pf（PurcellFilter）或 C 片，无法按旧规则裁切 Q 片地面")
    if q_chips:
        lbus = _um(design, pf.options.L_bus)
        for q in q_chips:
            ext[q] = [round(-0.5 * lbus + FLIP_INSET_UM, 4), c[1],
                      round(0.5 * lbus - FLIP_INSET_UM, 4), c[3]]
    return ext


def _chips(design) -> dict:
    ext = _chip_ground_extents_um(design)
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
REPLICA_KINDS = frozenset({"flip_unit"})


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


def _replica_groups(instances: list[dict]) -> list[dict]:
    """找出可以“建一套 + 沿 +x 复制”的实例组。只认 FlipUnit。"""
    buckets: dict[tuple, list[dict]] = {}
    for inst in instances:
        if inst.get("kind") not in REPLICA_KINDS:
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


def export_netlist(design=None, *, bridges: bool = True,
                   bridge_mode: str | None = None, merge_etches: bool = True,
                   **kwargs) -> dict:
    """从已摆好的设计序列化干净网表。不执行建模操作。

    ``design is None`` 时按 ``spec`` 组装默认阵列。
    """
    if design is None:
        design = _default_design()
    n_units = sum(1 for name in design.components if name.endswith("_res"))
    if n_units <= 0:
        n_units = int(getattr(spec, "UNITS", 0) or 0)
    pf = _pf_instance(design)
    instances: list[dict] = [pf]
    for i in range(n_units):
        instances.append(_resonator_instance(design, i))
        if f"u{i}_cbit" in design.components:
            instances.append(_polygon_instance(
                design, f"u{i}_cbit", "cbit", already_radiused=["cbit_neck_AB"]))
        if f"u{i}_unit" in design.components:
            instances.append(_polygon_instance(
                design, f"u{i}_unit", "flip_unit", already_radiused=False))
        if f"u{i}_moat" in design.components:
            instances.append(_polygon_instance(
                design, f"u{i}_moat", "qubit_moat", already_radiused=False))

    keepouts = _keepouts(design, n_units)
    mode = bridge_mode or spec.BRIDGE_MODE
    if bridges:
        bridge_block = _bridge_seeds(design, n_units, pf, keepouts, mode)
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
            "parts": [s["id"] for s in pf["segments"] if s["role"] == "bus"],
        })

    hygiene_block = {
        "method": "preboolean_collapse",
        "threshold_um": spec.HYGIENE_COLLAPSE_UM,
        "keep_min_edge_um": spec.HYGIENE_KEEP_EDGE_UM,
        "when": "pre_boolean",
    }
    replica_groups = _replica_groups(instances)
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
        "connections": _connections(design, n_units),
        "splice": _splice(design, n_units, pf, keepouts=keepouts, seed_cs=seed_cs),
        "bridges": bridge_block,
        "ports": _ports(design, pf),
        "chips": _chips(design),
        "hygiene": hygiene_block,
        "replica_groups": replica_groups,
        "derived": {
            "n_units": n_units,
            "L_ext_um": pf["L_ext_um"],
            "L_bus_um": pf["L_bus_um"],
            "pitch_um": _um(design, spec.PITCH),
        },
    }
    if merge_etches:
        data["merged_etches"] = _merge_etches_impl(instances, hygiene_block)
    errs = check_netlist_contract(data)
    if errs:
        raise ValueError("网表合同失败: " + "; ".join(errs))
    return data


def check_netlist_contract(data: dict) -> list[str]:
    """第 2.1 节最小合同。空列表 = 通过。"""
    bad: list[str] = []
    if not isinstance(data, dict):
        return ["网表不是对象"]
    if data.get("format") not in FORMATS:
        bad.append(f"缺 format={FORMAT}（旧值 qsim8-netlist 兼容）")
    if "splice" not in data:
        bad.append("拼接声明必须与段写在同一份文件")
    if "instances" not in data or not data["instances"]:
        bad.append("缺段与实例")
    if "connections" not in data or not data["connections"]:
        bad.append("缺连接")
    if "bridges" not in data:
        bad.append("缺种子桥")
    if "ports" not in data or not data["ports"]:
        bad.append("缺端口")
    units = data.get("units") or {}
    if units.get("length") not in ("um", "µm"):
        bad.append("单位未标注为 um")
    if "fillet_targets" in data:
        bad.append("不得把绝对 fillet_targets 当作合同")
    chips = data.get("chips") or {}
    for name, info in chips.items() if isinstance(chips, dict) else []:
        if isinstance(info, dict) and "fillet_targets" in info:
            bad.append(f"{name} 含绝对 fillet_targets")
    if "aedt_commands" in data or "modeling_steps" in data:
        bad.append("网表含建模步骤列表")
    inst = data.get("instances") or []
    segs = []
    for i in inst:
        segs.extend(i.get("segments") or [])
    ids = [s.get("id") or s.get("name") for s in segs]
    ids += [i.get("name") or i.get("id") for i in inst]
    has_stub = any("stub" in str(x) for x in ids)
    has_bus = any(str(x) in ("bus", "feed_L", "feed_M", "feed_R")
                  or str(x).startswith("feed_") for x in ids)
    if not (has_stub and has_bus):
        bad.append("不能只交付已并好的 bus_pf")
    splice = data.get("splice") or {}
    classes = (splice.get("fillet_feature_classes")
               or (splice.get("fillet") or {}).get("classes"))
    if not classes:
        bad.append("缺倒角特征类")
    bridges = data.get("bridges")
    if not isinstance(bridges, dict) or not (
            bridges.get("seeds") is not None or bridges.get("runs") is not None):
        if data.get("bridges") is not None:
            # 允许种子为空（-- 无桥），但结构必须是字典
            if not isinstance(bridges, dict):
                bad.append("桥必须以种子+座数结构表达")
    for p in data.get("ports") or []:
        if not (p.get("formula") or p.get("attach_formula")):
            bad.append(f"端口 {p.get('name')} 缺少公式")
    if not (data.get("chips") or data.get("derived")):
        bad.append("缺芯片与派生参数")
    bad.extend(_merged_etch_contract(data))
    bad.extend(_replica_contract(data))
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
        gid, _key, _raw = _v1_compat_etch_data(inst)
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
