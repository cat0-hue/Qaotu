# -*- coding: utf-8 -*-
"""纯 CPW 路径代数：段/弧 → 中心线与覆盖环，不碰 QM、Shapely 或 AEDT。

``out/build_hfss.py`` 为了能单文件拷到建模机，保留同一套实现（bare-``out/``
约束）；导出端用本模块把 PF 与谐振器的图元算成网表 ``sheets``。两份实现由
``tests/test_hygiene_parity.py`` 逐点钉住，改这里必须同步改渲染端副本。

段 schema 与渲染端 ``add_polyline_segments`` 一致：直线 ``{"type":"line",
"p0","p1"}``，圆弧 ``{"type":"arc","c","r","a0","a1","ccw"}``，坐标 µm。
"""
from __future__ import annotations

import math

#: 圆弧离散弦高（µm），与 build_hfss.NETLIST_ARC_SAGITTA_UM 一致。
NETLIST_ARC_SAGITTA_UM = 0.10


# ---------------- 段构造与集合操作 ----------------

def _L(p0, p1):
    return {"type": "line", "p0": [float(p0[0]), float(p0[1])],
            "p1": [float(p1[0]), float(p1[1])]}


def _A(c, r, a0, a1, ccw):
    return {"type": "arc", "c": [float(c[0]), float(c[1])], "r": float(r),
            "a0": float(a0), "a1": float(a1), "ccw": bool(ccw)}


def _arc_sweep(sg) -> float:
    d = sg["a1"] - sg["a0"]
    if sg["ccw"]:
        while d <= 1e-12:
            d += 2 * math.pi
    else:
        while d >= -1e-12:
            d -= 2 * math.pi
    return d


def _seg_start(sg):
    if sg["type"] == "line":
        return tuple(sg["p0"])
    return (sg["c"][0] + sg["r"] * math.cos(sg["a0"]),
            sg["c"][1] + sg["r"] * math.sin(sg["a0"]))


def _seg_end(sg):
    if sg["type"] == "line":
        return tuple(sg["p1"])
    return (sg["c"][0] + sg["r"] * math.cos(sg["a1"]),
            sg["c"][1] + sg["r"] * math.sin(sg["a1"]))


def _reverse_segments(segs):
    out = []
    for sg in reversed(segs):
        if sg["type"] == "line":
            out.append(_L(sg["p1"], sg["p0"]))
        else:
            out.append(_A(sg["c"], sg["r"], sg["a1"], sg["a0"], not sg["ccw"]))
    return out


def _drop_degenerate(segs, tol=1e-9):
    out = []
    for sg in segs:
        if sg["type"] == "line":
            if math.dist(sg["p0"], sg["p1"]) <= tol:
                continue
        elif abs(_arc_sweep(sg)) * sg["r"] <= tol:
            continue
        out.append(sg)
    return out


def check_closed_segments(segs, tol=1e-6):
    """段首尾相接且闭合；不闭合抛错（构造错误不得静默进 AEDT）。"""
    if not segs:
        raise ValueError("empty segment loop")
    for k, sg in enumerate(segs):
        nxt = segs[(k + 1) % len(segs)]
        gap = math.dist(_seg_end(sg), _seg_start(nxt))
        if gap > tol:
            raise ValueError(f"segment loop open at #{k}: gap {gap:.3g} µm")
    return True


def segments_to_ring(segs, sagitta_um: float = NETLIST_ARC_SAGITTA_UM):
    """段列表 → 折线环（不重复首点）。圆弧按弦高 ≤ sagitta 离散。"""
    pts = []
    for sg in segs:
        if sg["type"] == "line":
            pts.append(tuple(sg["p0"]))
            continue
        r = sg["r"]
        d = _arc_sweep(sg)
        if r > sagitta_um:
            step = 2.0 * math.acos(max(-1.0, 1.0 - sagitta_um / r))
            n = max(1, int(math.ceil(abs(d) / max(step, 1e-9))))
        else:
            n = 4
        for k in range(n):
            a = sg["a0"] + d * k / n
            pts.append((sg["c"][0] + r * math.cos(a), sg["c"][1] + r * math.sin(a)))
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > 1e-9:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) <= 1e-9:
        out.pop()
    return out


def _xf_point(p, th, ox, oy):
    c, s = math.cos(th), math.sin(th)
    return (ox + p[0] * c - p[1] * s, oy + p[0] * s + p[1] * c)


def transform_segments(segs, ang_deg: float = 0.0, ox: float = 0.0, oy: float = 0.0,
                       mirror_y: bool = False):
    """先（可选）关于 x 轴镜像，再绕原点转 ang_deg，再平移 (ox, oy)。"""
    th = math.radians(float(ang_deg))
    out = []
    for sg in segs:
        if sg["type"] == "line":
            p0, p1 = list(sg["p0"]), list(sg["p1"])
            if mirror_y:
                p0[1], p1[1] = -p0[1], -p1[1]
            out.append(_L(_xf_point(p0, th, ox, oy), _xf_point(p1, th, ox, oy)))
        else:
            c = list(sg["c"])
            a0, a1, ccw = sg["a0"], sg["a1"], sg["ccw"]
            if mirror_y:
                c[1] = -c[1]
                a0, a1, ccw = -a0, -a1, not ccw
            out.append(_A(_xf_point(c, th, ox, oy), sg["r"], a0 + th, a1 + th, ccw))
    return out


def _inst_frame(inst):
    """实例帧：旋转角（度）+ 平移（µm）。"""
    return (float(inst.get("orientation_deg", 0.0)),
            float(inst.get("pos_x_um", 0.0)), float(inst.get("pos_y_um", 0.0)))


def transform_points(pts, ang_deg=0.0, ox=0.0, oy=0.0):
    """局部点列 → 世界点列（绕原点转 ang_deg，再平移）。"""
    th = math.radians(float(ang_deg))
    return [_xf_point(p, th, ox, oy) for p in pts]


def _rect_segments(x0, y0, x1, y1):
    return [_L((x0, y0), (x1, y0)), _L((x1, y0), (x1, y1)),
            _L((x1, y1), (x0, y1)), _L((x0, y1), (x0, y0))]


# ---------------- Purcell filter：总线 + 支节 ----------------

def pf_bus_segments(pf: dict, etch: bool):
    lb, le = float(pf["L_bus_um"]), float(pf["L_ext_um"])
    w, gb = float(pf["w_um"]), float(pf["gap_bus_um"])
    hx = lb / 2 + le + (gb if etch else 0.0)
    hy = w / 2 + (gb if etch else 0.0)
    return _rect_segments(-hx, -hy, hx, hy)


def _stub_params(pf: dict, seg: dict):
    d = float(seg.get("d_um", pf["d_um"]))
    r = float(seg.get("R_um", pf["R_um"]))
    ws = float(seg.get("width_um", pf["w_stub_um"]))
    gs = float(seg.get("gap_um", pf["gap_stub_um"]))
    L = float(seg["length_um"])
    xj, side, sy = float(seg["xj_um"]), float(seg["side"]), float(seg["sy"])
    h = d - r
    s = L - h - 0.5 * math.pi * r
    return dict(d=d, r=r, ws=ws, gs=gs, L=L, xj=xj, side=side, sy=sy, h=h, s=s,
                xt=xj + side * (r + s))


def pf_stub_segments(pf: dict, seg: dict, etch: bool):
    """照 QM ``stub_points``：竖直段 → R 转弯 → 水平段 → 方头（短接，缝不外延）。"""
    q = _stub_params(pf, seg)
    hw = q["ws"] / 2 + (q["gs"] if etch else 0.0)
    y0 = 0.0 if etch else float(pf["w_um"]) / 2        # 金属从总线上沿对接；缝从总线中心起
    r, h, d, xj, side = q["r"], q["h"], q["d"], q["xj"], q["side"]
    if r <= hw:
        raise ValueError(f"{seg.get('id')}: R={r} <= half width {hw}")
    if q["s"] <= 0:
        raise ValueError(f"{seg.get('id')}: stub too short (s={q['s']:.3f} µm)")
    if h < y0 - 1e-9:
        raise ValueError(f"{seg.get('id')}: d-R={h} below start {y0}")
    cx = xj + side * r
    x_in, x_out, xt = xj + side * hw, xj - side * hw, q["xt"]
    a_in = 0.0 if side < 0 else math.pi
    ccw_in = side < 0
    segs = [
        _L((x_in, y0), (x_in, h)),
        _A((cx, h), r - hw, a_in, math.pi / 2, ccw_in),
        _L((cx, d - hw), (xt, d - hw)),
        _L((xt, d - hw), (xt, d + hw)),
        _L((xt, d + hw), (cx, d + hw)),
        _A((cx, h), r + hw, math.pi / 2, a_in, not ccw_in),
        _L((x_out, h), (x_out, y0)),
        _L((x_out, y0), (x_in, y0)),
    ]
    segs = _drop_degenerate(segs)
    if q["sy"] < 0:
        segs = transform_segments(segs, mirror_y=True)
    return segs


# ---------------- MeanderHanger：中心线 → 金属 / 缝 ----------------

def resonator_centerline_points(res: dict):
    segs = res["segments"]
    cpl = next(s for s in segs if s.get("role") == "coupling")
    arms = sorted((s for s in segs if s.get("role") == "arm"),
                  key=lambda s: int(s.get("index", 0)))
    pts = [(float(cpl["x0_local_um"]), float(cpl["y_local_um"])),
           (float(cpl["x1_local_um"]), float(cpl["y_local_um"]))]
    for a in arms:
        x0, x1, y = float(a["x0_local_um"]), float(a["x1_local_um"]), float(a["y_local_um"])
        if abs(pts[-1][0] - x0) > 1e-6:
            raise ValueError(f"{res.get('name')}: {a['id']} 起点 x={x0} 与上一段终点 "
                             f"x={pts[-1][0]} 不接")
        if abs(pts[-1][1] - y) > 1e-9:
            pts.append((x0, y))
        pts.append((x1, y))
    return pts


def fillet_polyline(pts, radius_um: float):
    """中心线折线在每个内部顶点按 R 倒圆 → 线 + 弧（QM 路径的 fillet 语义）。"""
    R = float(radius_um)
    n = len(pts)
    tangent = [0.0] * n
    turn = [None] * n
    for i in range(1, n - 1):
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        u1 = ((b[0] - a[0]) / math.dist(a, b), (b[1] - a[1]) / math.dist(a, b))
        u2 = ((c[0] - b[0]) / math.dist(b, c), (c[1] - b[1]) / math.dist(b, c))
        cr = u1[0] * u2[1] - u1[1] * u2[0]
        dt = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
        th = math.acos(dt)
        if th < 1e-9:
            continue
        tangent[i] = R * math.tan(th / 2)
        turn[i] = (u1, u2, cr)
    for i in range(n - 1):
        L = math.dist(pts[i], pts[i + 1])
        if tangent[i] + tangent[i + 1] > L + 1e-6:
            raise ValueError(f"fillet R={R} 不放下：边 {i} 长 {L:.3f} < "
                             f"{tangent[i] + tangent[i + 1]:.3f}")
    out = []
    cur = pts[0]
    for i in range(1, n):
        b = pts[i]
        if i < n - 1 and turn[i] is not None:
            u1, u2, cr = turn[i]
            t = tangent[i]
            t1 = (b[0] - u1[0] * t, b[1] - u1[1] * t)
            t2 = (b[0] + u2[0] * t, b[1] + u2[1] * t)
            nl = (-u1[1], u1[0]) if cr > 0 else (u1[1], -u1[0])
            c = (t1[0] + nl[0] * R, t1[1] + nl[1] * R)
            if math.dist(cur, t1) > 1e-9:
                out.append(_L(cur, t1))
            out.append(_A(c, R, math.atan2(t1[1] - c[1], t1[0] - c[0]),
                          math.atan2(t2[1] - c[1], t2[0] - c[0]), cr > 0))
            cur = t2
        else:
            if math.dist(cur, b) > 1e-9:
                out.append(_L(cur, b))
            cur = b
    return out


def _seg_dir(sg, at_end: bool):
    if sg["type"] == "line":
        dx, dy = sg["p1"][0] - sg["p0"][0], sg["p1"][1] - sg["p0"][1]
        L = math.hypot(dx, dy)
        return (dx / L, dy / L)
    a = sg["a1"] if at_end else sg["a0"]
    sgn = 1.0 if sg["ccw"] else -1.0
    return (-math.sin(a) * sgn, math.cos(a) * sgn)


def offset_path(prims, h: float):
    """把线+弧路径向左（行进方向左侧）偏 h（h<0 即向右）。"""
    out = []
    for sg in prims:
        if sg["type"] == "line":
            t = _seg_dir(sg, False)
            nl = (-t[1] * h, t[0] * h)
            out.append(_L((sg["p0"][0] + nl[0], sg["p0"][1] + nl[1]),
                          (sg["p1"][0] + nl[0], sg["p1"][1] + nl[1])))
        else:
            r = sg["r"] - h if sg["ccw"] else sg["r"] + h
            if r <= 1e-9:
                raise ValueError(f"offset {h} 超过转弯半径 {sg['r']}")
            out.append(_A(sg["c"], r, sg["a0"], sg["a1"], sg["ccw"]))
    return out


def _res_check_supported(res: dict):
    if res.get("mirror"):
        raise NotImplementedError(f"{res.get('name')}: mirror=True 未支持（源层同样不支持）")
    if str(res.get("termination", "open")).lower() != "open":
        raise NotImplementedError(f"{res.get('name')}: termination={res.get('termination')} 未支持")
    if not res.get("ground_short", True):
        raise NotImplementedError(f"{res.get('name')}: ground_short=False 未支持")


def _coupling_segment(segs):
    cpl = next((s for s in segs or [] if s.get("role") == "coupling"), None)
    if cpl is None:
        raise ValueError("谐振器段配方缺 role=coupling 的耦合段")
    return cpl


def is_x_mirrored_segments(segs) -> bool:
    """构造段是否已被水平镜像（耦合段方向 -x）。"""
    cpl = _coupling_segment(segs)
    return float(cpl["x1_local_um"]) < float(cpl["x0_local_um"])


def mirror_local_segments_x(segs):
    """段配方 ``x -> -x``（只动局部 x 坐标）。"""
    out = []
    for seg in segs or []:
        item = dict(seg)
        for key in ("x0_local_um", "x1_local_um"):
            if key in item:
                item[key] = -float(item[key])
        out.append(item)
    return out


def _mirror_prims_x(prims):
    """线+弧路径 ``x -> -x``：圆心/端点取反，角度 a -> pi-a，绕向反转。"""
    out = []
    for sg in prims:
        if sg["type"] == "line":
            out.append(_L((-sg["p0"][0], sg["p0"][1]),
                          (-sg["p1"][0], sg["p1"][1])))
        else:
            out.append(_A((-sg["c"][0], sg["c"][1]), sg["r"],
                          math.pi - sg["a0"], math.pi - sg["a1"],
                          not sg["ccw"]))
    return out


def resonator_segments(res: dict, etch: bool):
    """MeanderHanger 局部几何：金属 = 中心线 ±w/2 平头；
    缝 = 金属外扩 g 圆角（开路端），短接端在 x0 处平切（只留落在总线缝里的 1/4 圆）。

    构造式样假定短接端在 -x、总线朝 +y。水平镜像后这两个约定不再同时
    成立（路径左法向翻到背向总线），所以先把段配方镜像回规范朝向，构造
    完再把线+弧整体 ``x -> -x``；结果就是规范几何的严格镜像。
    """
    _res_check_supported(res)
    flip = is_x_mirrored_segments(res.get("segments") or [])
    if flip:
        res = dict(res, segments=mirror_local_segments_x(res.get("segments")))
    segs = _resonator_segments_canonical(res, etch)
    return _mirror_prims_x(segs) if flip else segs


def _resonator_segments_canonical(res: dict, etch: bool):
    w, g = float(res["trace_width_um"]), float(res["trace_gap_um"])
    prims = fillet_polyline(resonator_centerline_points(res), float(res["fillet_um"]))
    S, E = _seg_start(prims[0]), _seg_end(prims[-1])
    t0, t1 = _seg_dir(prims[0], False), _seg_dir(prims[-1], True)
    n0, n1 = (-t0[1], t0[0]), (-t1[1], t1[0])
    hw = w / 2

    def P(o, n, k, t=None, j=0.0):
        x = o[0] + n[0] * k + (t[0] * j if t else 0.0)
        y = o[1] + n[1] * k + (t[1] * j if t else 0.0)
        return (x, y)

    if not etch:
        left = offset_path(prims, hw)
        right = _reverse_segments(offset_path(prims, -hw))
        segs = (left + [_L(P(E, n1, hw), P(E, n1, -hw))]
                + right + [_L(P(S, n0, -hw), P(S, n0, hw))])
        return _drop_degenerate(segs)

    h2 = hw + g
    left = offset_path(prims, h2)
    right = _reverse_segments(offset_path(prims, -h2))
    ang = lambda v: math.atan2(v[1], v[0])                      # noqa: E731
    end_cap = [
        _A(P(E, n1, hw), g, ang(n1), ang(t1), False),
        _L(P(E, n1, hw, t1, g), P(E, n1, -hw, t1, g)),
        _A(P(E, n1, -hw), g, ang(t1), ang((-n1[0], -n1[1])), False),
    ]
    start = [
        _L(P(S, n0, -h2), P(S, n0, hw)),
        _L(P(S, n0, hw), P(S, n0, hw, t0, -g)),
        _A(P(S, n0, hw), g, ang((-t0[0], -t0[1])), ang(n0), False),
    ]
    segs = _drop_degenerate(left + end_cap + right + start)
    # 源层还把缝裁到总线金属下沿（y ≤ -bus_w/2）。本几何里该裁切是空操作，
    # 若参数让它不再是空操作就报错，不静默画出与源层不同的缝。
    y_top = -float(res.get("bus_width_um", w)) / 2
    ymax = max(p[1] for p in segments_to_ring(segs))
    if ymax > y_top + 1e-6:
        raise NotImplementedError(
            f"{res.get('name')}: 缝上沿 {ymax:.4f} 超过总线金属下沿 {y_top}，需要裁切（未实现）")
    return segs


# ---------------- 倒角特征点（世界坐标由贡献层用 transform_points 落） ----------------
# 动作与历史上 build_hfss.feature_fillet_targets 的按 kind 计算逐点一致；
# 导出端把结果写进网表顶层 ``features``，渲染端只分组不再重算。

def resonator_feature_points(res: dict, classes=None):
    """谐振器特征点：短接端 2 点 + 第一转弯 23° 尖角 1 点（实例局部坐标）。

    ``classes`` 给出时只算其中声明的类（与旧渲染端按 ``splice.fillet.classes``
    过滤一致）；``None`` 表示全部。水平镜像时先镜像回规范朝向计算，再把
    点 ``x -> -x``，与几何构造同一套约定。
    """
    _res_check_supported(res)
    flip = is_x_mirrored_segments(res.get("segments") or [])
    if flip:
        res = dict(res, segments=mirror_local_segments_x(res.get("segments")))
    out = _resonator_feature_points_canonical(res, classes)
    if flip:
        out = [(cls, (-p[0], p[1])) for cls, p in out]
    return out


def _resonator_feature_points_canonical(res: dict, classes=None):
    segs = res["segments"]
    cpl = next(s for s in segs if s.get("role") == "coupling")
    w, g = float(res["trace_width_um"]), float(res["trace_gap_um"])
    x0, yc = float(cpl["x0_local_um"]), float(cpl["y_local_um"])
    out = []
    if classes is None or "res_shorted_end_ground" in classes:
        out.append(("res_shorted_end_ground", (x0, yc - w / 2)))
        out.append(("res_shorted_end_ground", (x0, yc - w / 2 - g)))
    if classes is None or "tip_23deg" in classes:
        prims = fillet_polyline(resonator_centerline_points(res),
                                float(res["fillet_um"]))
        arc = next((p for p in prims if p["type"] == "arc"), None)
        if arc is None:
            raise ValueError(f"{res.get('name')}: 没有第一转弯，tip_23deg 无从定义")
        rho = (arc["r"] + w / 2 + g if not arc["ccw"]
               else arc["r"] - (w / 2 + g))
        y_line = -(float(res["bus_width_um"]) / 2 + float(res["bus_gap_um"]))
        dy = y_line - arc["c"][1]
        if abs(dy) >= rho:
            raise ValueError(f"{res.get('name')}: 第一转弯缝外沿与总线缝下沿不相交")
        dx = math.sqrt(rho * rho - dy * dy)
        x1 = float(cpl["x1_local_um"])
        xs = [arc["c"][0] + dx, arc["c"][0] - dx]
        xt = min(xs, key=lambda x: abs(x - x1))
        out.append(("tip_23deg", (xt, y_line)))
    return out


def pf_stub_feature_points(pf: dict, seg: dict, classes=None):
    """PF 支节特征点：末端 2 点、T 结 A/B 2 点、基部 C/D 2 点（实例局部坐标）。"""
    q = _stub_params(pf, seg)
    he = q["ws"] / 2 + q["gs"]
    sy = q["sy"]
    out = []
    if classes is None or "stub_tip_ground" in classes:
        out.append(("stub_tip_ground", (q["xt"], sy * (q["d"] - he))))
        out.append(("stub_tip_ground", (q["xt"], sy * (q["d"] + he))))
    if classes is None or "stub_tip_metal" in classes:
        # 缝隙末端与中心导体之间构成的直角（金属尖端两角）
        hw = q["ws"] / 2
        out.append(("stub_tip_metal", (q["xt"], sy * (q["d"] - hw))))
        out.append(("stub_tip_metal", (q["xt"], sy * (q["d"] + hw))))
    if classes is None or "pf_metal_AB" in classes:
        y_m = sy * float(pf["w_um"]) / 2
        for dx in (-q["ws"] / 2, q["ws"] / 2):
            out.append(("pf_metal_AB", (q["xj"] + dx, y_m)))
    if classes is None or "stub_base_gap_CD" in classes:
        y_gap = sy * (float(pf["w_um"]) / 2 + float(pf["gap_bus_um"]))
        for dx in (-he, he):
            out.append(("stub_base_gap_CD", (q["xj"] + dx, y_gap)))
    return out
